package app.cheddar.phone;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.NotificationManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.List;

/** Cheddar's own page, and what the app needs to ring. */
public final class MainActivity extends Activity {
    private static final int ASK = 1, ASK_PAGE = 2, FILE = 3;

    private final Runnable look = this::show;
    private WebView page;
    private String at = "";         // the host that the page shows
    private android.app.AlertDialog question;
    private Intent dial;            // to call once the microphone is allowed
    private PermissionRequest wanted;
    private ValueCallback<Uri[]> files;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setContentView(R.layout.main);
        page = findViewById(R.id.page);
        page.getSettings().setJavaScriptEnabled(true);
        page.getSettings().setDomStorageEnabled(true);
        page.getSettings().setMediaPlaybackRequiresUserGesture(false);
        page.getSettings().setAllowFileAccess(false);
        page.getSettings().setAllowContentAccess(false);
        page.getSettings().setUserAgentString(page.getSettings().getUserAgentString() + " CheddarApp/" + version());
        page.setWebViewClient(new Pages());
        page.setWebChromeClient(new Asks());
        findViewById(R.id.fix).setOnClickListener(v -> fix());
        findViewById(R.id.again).setOnClickListener(v -> open());
        open(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        open(intent);
    }

    @Override
    protected void onStart() {
        super.onStart();
        CallService.watch(look, true);
        CallService.start(this, null);
        show();
    }

    @Override
    protected void onStop() {
        super.onStop();
        CallService.watch(look, false);
    }

    @Override
    protected void onDestroy() {
        if (question != null) question.dismiss();
        page.destroy();
        super.onDestroy();
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {
        if (page.canGoBack()) page.goBack();
        else super.onBackPressed();
    }

    private String version() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (PackageManager.NameNotFoundException e) {
            return "1";
        }
    }

    // -- connecting --------------------------------------------------------------------------------------------------

    private void open(Intent intent) {
        setIntent(intent);          // Android can start this screen anew while the question is there: then it asks again
        Uri link = intent.getData();
        if (link != null && "cheddar".equals(link.getScheme()) && "pair".equals(link.getHost())) {
            String host = link.getQueryParameter("host"), key = link.getQueryParameter("key");
            if (Pairing.good(host, key)) {
                // Any page can hold such a link, so somebody has to say yes to the address.
                if (question != null) question.dismiss();
                question = new android.app.AlertDialog.Builder(this).setTitle(R.string.connect_title).setMessage(getString(R.string.connect_text, host))
                        .setPositiveButton(R.string.connect, (d, w) -> {
                            intent.setData(null);
                            CallService.pair(this, host, key);
                            open();
                            ask();
                        }).setNegativeButton(R.string.cancel, (d, w) -> intent.setData(null)).setOnCancelListener(d -> intent.setData(null)).show();
            }
        }
        open();
        if (CallService.kept(this).contains("key")) ask();
    }

    private void open() {
        SharedPreferences kept = CallService.kept(this);
        String host = kept.getString("host", ""), key = kept.getString("key", "");
        show();
        if (host.isEmpty() || key.isEmpty()) return;
        at = host;
        CookieManager.getInstance().setCookie(Pairing.address(host), "key=" + key + "; Path=/; HttpOnly; SameSite=Lax" + (Pairing.plain(host) ? "" : "; Secure"),
                yes -> page.loadUrl(Pairing.address(host) + "/phone"));
    }

    private void ask() {
        List<String> missing = new ArrayList<>();
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) missing.add(Manifest.permission.RECORD_AUDIO);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            missing.add(Manifest.permission.POST_NOTIFICATIONS);
        if (!missing.isEmpty()) requestPermissions(missing.toArray(new String[0]), ASK);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] what, int[] answers) {
        boolean microphone = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        if (code == ASK && dial != null) {
            Intent now = dial;
            dial = null;
            if (microphone) call(now);
        }
        if (code == ASK_PAGE && wanted != null) {
            give(wanted);
            wanted = null;
        }
        show();
    }

    // -- the line at the top: what still keeps it from ringing, one thing at a time ----------------------------------

    /** What is missing: 0 nothing, or a sentence. */
    private int missing() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return R.string.need_microphone;
        NotificationManager notes = getSystemService(NotificationManager.class);
        if (!notes.areNotificationsEnabled()) return R.string.need_notifications;
        if (Build.VERSION.SDK_INT >= 34 && !notes.canUseFullScreenIntent()) return R.string.need_screen;
        if (!getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(getPackageName())) return R.string.need_battery;
        return 0;
    }

    private void show() {
        boolean known = CallService.kept(this).contains("key");
        int missing = known ? missing() : 0;
        findViewById(R.id.start).setVisibility(known ? View.GONE : View.VISIBLE);
        page.setVisibility(known ? View.VISIBLE : View.GONE);
        TextView status = findViewById(R.id.status), fix = findViewById(R.id.fix);
        ((TextView) findViewById(R.id.start_text)).setText(CallService.removed ? R.string.start_again : R.string.start);
        status.setText(missing != 0 ? getString(missing) : CallService.status);
        findViewById(R.id.bar).setVisibility(known ? View.VISIBLE : View.GONE);
        fix.setVisibility(missing != 0 ? View.VISIBLE : View.GONE);
    }

    @SuppressLint("BatteryLife")
    private void fix() {
        int missing = missing();
        Uri me = Uri.parse("package:" + getPackageName());
        Intent where = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, me);
        if (missing == R.string.need_notifications) where = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
        else if (missing == R.string.need_screen && Build.VERSION.SDK_INT >= 34) where = new Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, me);
        else if (missing == R.string.need_battery) where = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, me);
        try {
            startActivity(where);
        } catch (ActivityNotFoundException e) {     // some makers leave these pages out
            startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, me));
        }
    }

    // -- the page ----------------------------------------------------------------------------------------------------

    private void call(Intent what) {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            dial = what;
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, ASK);
            return;
        }
        CallService s = CallService.here;
        if (s == null) return;
        s.dial(what.getStringExtra("to"), what.getStringExtra("name"));
        startActivity(new Intent(this, CallActivity.class));
    }

    private final class Pages extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri link = request.getUrl();
            if ("cheddar".equals(link.getScheme())) {
                if ("dial".equals(link.getHost()) && request.hasGesture() && ours(Uri.parse(String.valueOf(view.getUrl()))))
                    call(new Intent().putExtra("to", link.getQueryParameter("to")).putExtra("name", link.getQueryParameter("name")));
                if ("update".equals(link.getHost()) && request.hasGesture()) {
                    String host = CallService.kept(MainActivity.this).getString("host", ""), key = CallService.kept(MainActivity.this).getString("key", "");
                    show(Uri.parse(Pairing.address(host) + "/phone?key=" + key));       // apps are installed from the browser
                }
                return true;
            }
            if (ours(link)) return false;
            if (request.hasGesture() && ("https".equals(link.getScheme()) || "http".equals(link.getScheme()) || "mailto".equals(link.getScheme()))) show(link);
            return true;
        }

        private void show(Uri link) {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, link));
            } catch (ActivityNotFoundException e) {
                // nothing on this phone opens it
            }
        }

        @Override
        public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) {
            findViewById(R.id.lost).setVisibility(View.GONE);
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) findViewById(R.id.lost).setVisibility(View.VISIBLE);
        }
    }

    private boolean ours(Uri link) {
        return !at.isEmpty() && Pairing.address(at).equals(link.getScheme() + "://" + link.getAuthority());
    }

    private static List<String> permissions(PermissionRequest request) {
        List<String> all = new ArrayList<>();
        for (String one : request.getResources()) {
            if (one.equals(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) all.add(Manifest.permission.RECORD_AUDIO);
            if (one.equals(PermissionRequest.RESOURCE_VIDEO_CAPTURE)) all.add(Manifest.permission.CAMERA);
        }
        return all;
    }

    /** Give the page what the person has given the app. */
    private void give(PermissionRequest request) {
        for (String one : permissions(request))
            if (checkSelfPermission(one) != PackageManager.PERMISSION_GRANTED) {
                request.deny();
                return;
            }
        request.grant(request.getResources());
    }

    private final class Asks extends WebChromeClient {
        @Override
        public void onPermissionRequest(PermissionRequest request) {
            List<String> needed = permissions(request);
            if (needed.isEmpty() || !ours(request.getOrigin())) {
                request.deny();
                return;
            }
            needed.removeIf(p -> checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED);
            if (needed.isEmpty()) {
                give(request);
                return;
            }
            wanted = request;
            requestPermissions(needed.toArray(new String[0]), ASK_PAGE);
        }

        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> to, FileChooserParams what) {
            if (files != null) files.onReceiveValue(null);
            files = to;
            try {
                startActivityForResult(what.createIntent(), FILE);
            } catch (ActivityNotFoundException e) {
                files = null;
                return false;
            }
            return true;
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != FILE || files == null) return;
        files.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
        files = null;
    }
}
