package app.cheddar.phone;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.view.WindowManager;
import android.widget.TextView;

/** The screen of a call. It also shows while the phone is locked. */
public final class CallActivity extends Activity {
    private static final int ASK = 1;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable look = this::show, tick = this::tick;
    private Call call;
    private boolean asked;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON);
        }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        setContentView(R.layout.call);
        findViewById(R.id.answer).setOnClickListener(v -> answer());
        findViewById(R.id.end).setOnClickListener(v -> {
            CallService s = CallService.here;
            if (s != null) s.end();
            else finish();
        });
        findViewById(R.id.mute).setOnClickListener(v -> {
            CallService s = CallService.here;
            if (s != null && call != null) s.mute(!call.muted);
            show();
        });
        findViewById(R.id.loud).setOnClickListener(v -> {
            CallService s = CallService.here;
            if (s != null && call != null) s.loud(!call.speaker);
            show();
        });
        if (saved == null) begin(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        begin(intent);
    }

    private void begin(Intent intent) {
        call = CallService.now();
        asked = false;
        if (CallService.ANSWER.equals(intent.getAction())) answer();
    }

    @Override
    protected void onStart() {
        super.onStart();
        CallService.watch(look, true);
        show();
        tick();
    }

    @Override
    protected void onStop() {
        super.onStop();
        CallService.watch(look, false);
        main.removeCallbacks(tick);
    }

    private void answer() {
        CallService s = CallService.here;
        if (s == null) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            s.answer();
        } else if (!asked) {
            asked = true;
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, ASK);
        } else {
            s.end();        // refused: there is nothing to talk with
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] what, int[] answers) {
        if (code == ASK && answers.length > 0) answer();        // none: the question was closed by turning the phone
        if (answers.length == 0) asked = false;
    }

    private void tick() {
        main.removeCallbacks(tick);
        show();
        if (call != null && call.state != Call.OVER) main.postDelayed(tick, 1000);
    }

    private void show() {
        Call now = CallService.now();
        if (now != null) call = now;
        if (call == null) {
            finish();
            return;
        }
        int state = call.state;
        ((TextView) findViewById(R.id.name)).setText(call.name);
        String words = call.words.isEmpty() ? getString(R.string.calls_you) : call.words;
        if (state == Call.CALLING) words = getString(call.away ? R.string.connecting_again : R.string.calling);
        else if (state == Call.CONNECTING) words = getString(R.string.connecting);
        else if (state == Call.OVER) words = call.end;
        else if (call.away) words = getString(R.string.connecting_again);
        else if (state == Call.TALKING) {
            long s = (SystemClock.elapsedRealtime() - call.since) / 1000;
            words = String.format("%d:%02d", s / 60, s % 60);
        }
        ((TextView) findViewById(R.id.words)).setText(words);
        findViewById(R.id.answer).setVisibility(state == Call.RINGING ? View.VISIBLE : View.GONE);
        findViewById(R.id.during).setVisibility(state == Call.TALKING ? View.VISIBLE : View.INVISIBLE);
        TextView end = findViewById(R.id.end), mute = findViewById(R.id.mute), loud = findViewById(R.id.loud);
        end.setText(state == Call.RINGING ? R.string.decline : R.string.hang_up);
        mute.setSelected(call.muted);
        mute.setText(call.muted ? R.string.muted : R.string.mute);
        loud.setSelected(call.speaker);
        if (state == Call.OVER) {
            end.setVisibility(View.GONE);
            main.postDelayed(this::finish, 1800);
        }
    }
}
