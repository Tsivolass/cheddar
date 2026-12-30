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
    static final String TALK = "app.cheddar.phone.TALK", PHOTO = "app.cheddar.phone.PHOTO";
    private static final int ASK = 1, ASK_PAGE = 2, FILE = 3, ASK_PLACE = 4, ASK_ALWAYS = 5;
    private static final int LONGEST = 1920;        // pixels of a photo
    private static final int BIGGEST = 20 << 20;    // bytes of a file

    private final Runnable look = this::show;
    private WebView page;
    private String at = "";         // the host that the page shows
    private android.app.AlertDialog question;
    private Intent dial;            // to call once the microphone is allowed and there is a line
    private long dialled;           // since when
    private String shared;          // what the page should do with something from the Share menu, once it is there
    private boolean opened;         // the page is there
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
        findViewById(R.id.keep).setOnClickListener(v -> keep());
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

    /** On the screen that says that Cheddar can't be reached. */
    private void keep() {
        android.widget.EditText words = findViewById(R.id.later);
        String said = words.getText().toString().trim();
        if (said.isEmpty()) return;
        CallService.keepForLater(this, said);
        words.setText("");
        android.widget.Toast.makeText(this, R.string.kept, android.widget.Toast.LENGTH_LONG).show();
    }

    // -- connecting --------------------------------------------------------------------------------------------------

    private void open(Intent intent) {
        String action = intent.getAction() == null ? "" : intent.getAction();
        boolean known = CallService.kept(this).contains("key"), old = (intent.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0;
        if (known && !old && action.equals(TALK)) call(new Intent().putExtra("to", "cheddar").putExtra("name", "Cheddar"));
        if (known && !old && action.equals(Intent.ACTION_SEND)) share(intent);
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
        boolean photo = known && !old && action.equals(PHOTO);
        if (opened && photo) page.evaluateJavascript("location.hash = '#photo'", null);
        else if (!opened) open(photo ? "#photo" : "");
        if (known) ask();
    }

    private void open() {
        open("");
    }

    private void open(String part) {
        SharedPreferences kept = CallService.kept(this);
        String host = kept.getString("host", ""), key = kept.getString("key", "");
        show();
        if (host.isEmpty() || key.isEmpty()) return;
        at = host;
        CookieManager.getInstance().setCookie(Pairing.address(host), "key=" + key + "; Path=/; HttpOnly; SameSite=Lax" + (Pairing.plain(host) ? "" : "; Secure"),
                yes -> page.loadUrl(Pairing.address(host) + "/pocket?phone=" + kept.getString("id", "") + part));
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
        if (code == ASK_PLACE) places();
        if (code == ASK_ALWAYS) CallService.place(this);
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
        findViewById(R.id.bar).setVisibility(known && (missing != 0 || !CallService.connected) ? View.VISIBLE : View.GONE);
        if (dial != null && CallService.connected && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) call(dial);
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
        if (s == null || !CallService.connected) {      // from a widget the app starts first, and then the line
            if (dial == null) dialled = android.os.SystemClock.elapsedRealtime();
            dial = what;
            CallService.check(this);
            page.postDelayed(this::late, 12_000);
            return;
        }
        dial = null;
        s.dial(what.getStringExtra("to"), what.getStringExtra("name"));
        startActivity(new Intent(this, CallActivity.class));
    }

    private void late() {
        if (dial == null || android.os.SystemClock.elapsedRealtime() - dialled < 11_000) return;
        dial = null;
        android.widget.Toast.makeText(this, R.string.no_line, android.widget.Toast.LENGTH_LONG).show();
    }

    // -- where this phone is -----------------------------------------------------------------------------------------

    private void places(boolean on) {
        Where.keep(this, on);
        List<String> missing = new ArrayList<>();
        if (on && !Where.allowed(this)) java.util.Collections.addAll(missing, Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION);
        if (on && !Car.allowed(this)) missing.add(Manifest.permission.BLUETOOTH_CONNECT);       // to notice where the car was left
        if (missing.isEmpty()) places();
        else requestPermissions(missing.toArray(new String[0]), ASK_PLACE);
    }

    private void places() {
        if (Where.on(this) && !Where.allowed(this)) {
            Where.keep(this, false);
            android.widget.Toast.makeText(this, R.string.need_place, android.widget.Toast.LENGTH_LONG).show();
        } else if (Where.on(this) && !Where.always(this) && Build.VERSION.SDK_INT >= 29) {
            CallService.place(this);
            new android.app.AlertDialog.Builder(this).setTitle(R.string.always_title).setMessage(R.string.always_text)
                    .setPositiveButton(R.string.go_on, (d, w) -> requestPermissions(new String[] {Manifest.permission.ACCESS_BACKGROUND_LOCATION}, ASK_ALWAYS)).setNegativeButton(R.string.not_now, null).show();
            return;
        }
        CallService.place(this);
    }

    // -- something from another app -----------------------------------------------------------------------------------

    @SuppressWarnings("deprecation")
    private void share(Intent intent) {
        Uri from = intent.getParcelableExtra(Intent.EXTRA_STREAM);
        String text = intent.getStringExtra(Intent.EXTRA_TEXT);
        if (from == null && text != null) {
            shared = "window.sharedText && sharedText(" + org.json.JSONObject.quote(text.substring(0, Math.min(text.length(), 5000))) + ")";
            pass();
        }
        if (from == null || !"content".equals(from.getScheme())) return;
        String sort = getContentResolver().getType(from);
        if (sort == null || !sort.startsWith("image/")) {
            new Thread(() -> send(from), "file").start();
            return;
        }
        new Thread(() -> {
            try {
                android.graphics.Bitmap photo;
                if (Build.VERSION.SDK_INT >= 28) {
                    photo = android.graphics.ImageDecoder.decodeBitmap(android.graphics.ImageDecoder.createSource(getContentResolver(), from), (decoder, about, source) -> {
                        decoder.setAllocator(android.graphics.ImageDecoder.ALLOCATOR_SOFTWARE);
                        int most = Math.max(about.getSize().getWidth(), about.getSize().getHeight());
                        if (most > LONGEST) decoder.setTargetSize(Math.max(1, about.getSize().getWidth() * LONGEST / most), Math.max(1, about.getSize().getHeight() * LONGEST / most));
                    });
                } else {
                    photo = android.provider.MediaStore.Images.Media.getBitmap(getContentResolver(), from);
                }
                java.io.ByteArrayOutputStream jpeg = new java.io.ByteArrayOutputStream();
                photo.compress(android.graphics.Bitmap.CompressFormat.JPEG, 88, jpeg);
                String data = android.util.Base64.encodeToString(jpeg.toByteArray(), android.util.Base64.NO_WRAP);
                runOnUiThread(() -> {
                    shared = "window.sharedPhoto && sharedPhoto('" + data + "')";       // only letters, digits, + / and =
                    pass();
                });
            } catch (java.io.IOException | RuntimeException e) {
                android.util.Log.w("Cheddar", "no photo", e);
                runOnUiThread(() -> android.widget.Toast.makeText(this, R.string.no_photo, android.widget.Toast.LENGTH_LONG).show());
            }
        }, "photo").start();
    }

    /** A file, straight to the computer. */
    private void send(Uri from) {
        String said = getString(R.string.no_file);
        try (java.io.InputStream in = getContentResolver().openInputStream(from)) {
            String name = "file";
            try (android.database.Cursor about = getContentResolver().query(from, new String[] {android.provider.OpenableColumns.DISPLAY_NAME}, null, null, null)) {
                if (about != null && about.moveToFirst() && about.getString(0) != null) name = about.getString(0);
            }
            java.io.ByteArrayOutputStream all = new java.io.ByteArrayOutputStream();
            byte[] some = new byte[65_536];
            for (int n; in != null && (n = in.read(some)) > 0 && all.size() <= BIGGEST; ) all.write(some, 0, n);
            if (all.size() > BIGGEST) said = getString(R.string.big_file);
            else if (all.size() > 0) said = post(name, all.toByteArray());
        } catch (java.io.IOException | org.json.JSONException | RuntimeException e) {
            android.util.Log.w("Cheddar", "no file: " + e.getClass().getSimpleName());
        }
        String words = said;
        runOnUiThread(() -> android.widget.Toast.makeText(this, words, android.widget.Toast.LENGTH_LONG).show());
    }

    private String post(String name, byte[] data) throws java.io.IOException, org.json.JSONException {
        String host = CallService.kept(this).getString("host", ""), key = CallService.kept(this).getString("key", "");
        byte[] head = ("{\"name\":" + org.json.JSONObject.quote(name) + ",\"data\":\"").getBytes(java.nio.charset.StandardCharsets.UTF_8), middle = android.util.Base64.encode(data, android.util.Base64.NO_WRAP), tail = {'"', '}'};
        java.net.HttpURLConnection to = (java.net.HttpURLConnection) new java.net.URL(Pairing.address(host) + "/api/onthego/file").openConnection();
        try {
            to.setConnectTimeout(15_000);
            to.setReadTimeout(60_000);
            to.setInstanceFollowRedirects(false);
            to.setRequestProperty("Cookie", "key=" + key);
            to.setRequestProperty("X-Cheddar", "1");
            to.setRequestProperty("Content-Type", "application/json");
            to.setDoOutput(true);
            to.setFixedLengthStreamingMode(head.length + middle.length + tail.length);
            try (java.io.OutputStream out = to.getOutputStream()) {
                out.write(head);
                out.write(middle);
                out.write(tail);
            } catch (java.io.IOException e) {
                return getString(R.string.no_line);
            }
            java.io.InputStream answer = to.getResponseCode() < 400 ? to.getInputStream() : to.getErrorStream();
            java.util.Scanner all = new java.util.Scanner(answer, "UTF-8").useDelimiter("\\A");
            org.json.JSONObject said = new org.json.JSONObject(all.hasNext() ? all.next() : "{}");
            return said.optString("text", said.optString("error", getString(R.string.no_file)));
        } catch (java.net.SocketTimeoutException | java.net.ConnectException | java.net.UnknownHostException e) {
            return getString(R.string.no_line);
        } finally {
            to.disconnect();
        }
    }

    private void pass() {
        if (!opened || shared == null) return;
        page.evaluateJavascript(shared, null);
        shared = null;
    }

    private final class Pages extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri link = request.getUrl();
            if ("cheddar".equals(link.getScheme())) {
                if ("dial".equals(link.getHost()) && ours(Uri.parse(String.valueOf(view.getUrl()))))        // also by itself, after an SOS
                    call(new Intent().putExtra("to", link.getQueryParameter("to")).putExtra("name", link.getQueryParameter("name")));
                boolean mine = ours(Uri.parse(String.valueOf(view.getUrl())));
                if ("gps".equals(link.getHost()) && mine) places("1".equals(link.getQueryParameter("on")));
                if ("widget".equals(link.getHost()) && mine && !Widgets.offer(MainActivity.this, link.getQueryParameter("which")))
                    android.widget.Toast.makeText(MainActivity.this, R.string.by_hand, android.widget.Toast.LENGTH_LONG).show();
                if ("update".equals(link.getHost()) && request.hasGesture()) {
                    String host = CallService.kept(MainActivity.this).getString("host", ""), key = CallService.kept(MainActivity.this).getString("key", "");
                    show(Uri.parse(Pairing.address(host) + "/phone?key=" + key));       // apps are installed from the browser
                }
                return true;
            }
            if (ours(link)) return false;
            if ("tel".equals(link.getScheme()) && ours(Uri.parse(String.valueOf(view.getUrl())))) {
                try {
                    startActivity(new Intent(Intent.ACTION_DIAL, link));        // the number is there, and the person presses call
                } catch (ActivityNotFoundException e) {
                    // a tablet without a telephone
                }
                return true;
            }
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
            opened = false;
            findViewById(R.id.lost).setVisibility(View.GONE);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            opened = ours(Uri.parse(url)) && "/pocket".equals(Uri.parse(url).getPath());
            pass();
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, android.webkit.WebResourceResponse answer) {
            // A Cheddar that is older than this app only has the page for calls.
            if (request.isForMainFrame() && answer.getStatusCode() == 404 && "/pocket".equals(request.getUrl().getPath())) view.loadUrl(Pairing.address(at) + "/phone");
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
