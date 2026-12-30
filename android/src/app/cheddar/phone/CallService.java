package app.cheddar.phone;

import android.Manifest;
import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Person;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import java.security.SecureRandom;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArraySet;
import org.json.JSONObject;

/** Stays there all the time and holds the line to Cheddar, so that the phone rings at once. */
public final class CallService extends Service implements Line.Ears {
    static final String ANSWER = "answer", END = "end", CHECK = "check", GUARD = "guard", SAY = "say";
    private static final int STAYS = 1, RINGS = 2, MISSED = 3, SAYS = 4;
    private static final long CHECK_EVERY = 15 * 60_000;
    private static final long DARK = 2_000;          // so long the screen may take to light up

    static volatile CallService here;           // null while it isn't running
    static volatile String status = "Not connected yet.";
    static volatile boolean connected;
    static volatile boolean removed;            // Cheddar's owner took this phone off the list
    private static final Set<Runnable> screens = new CopyOnWriteArraySet<>();      // told on the main thread: look again

    private final Handler main = new Handler(Looper.getMainLooper());
    private Line line;
    private Where where;
    private Car car;
    private volatile Call call;
    private volatile Sound sound;
    private Bell bell;
    private PowerManager.WakeLock awake, nearEar;
    private ConnectivityManager.NetworkCallback networks;

    // -- what is remembered ------------------------------------------------------------------------------------------

    static SharedPreferences kept(Context context) {
        return context.getSharedPreferences("cheddar", MODE_PRIVATE);
    }

    static void pair(Context context, String host, String key) {
        SharedPreferences kept = kept(context);
        SharedPreferences.Editor now = kept.edit().putString("host", host).putString("key", key);
        if (!kept.contains("id")) {
            StringBuilder id = new StringBuilder();
            byte[] some = new byte[16];
            new SecureRandom().nextBytes(some);
            for (byte b : some) id.append(Character.forDigit(b >> 4 & 15, 16)).append(Character.forDigit(b & 15, 16));
            now.putString("id", id.toString());
        }
        now.apply();
        removed = false;
        if (here != null) here.connect();
        else start(context, null);
    }

    static void start(Context context, Intent what) {
        if (!kept(context).contains("key")) return;
        Intent start = what != null ? what : new Intent();
        try {
            context.startForegroundService(start.setClass(context, CallService.class));
        } catch (IllegalStateException e) {
            // Android doesn't let it start from the background just now. The next time the app is opened, it will.
        }
    }

    static void watch(Runnable screen, boolean yes) {
        if (yes) screens.add(screen);
        else screens.remove(screen);
    }

    /** Now and then: is the line still good? */
    static void check(Context context) {
        CallService s = here;
        if (s == null || s.line == null) start(context, null);
        else {
            if (!s.line.alive()) s.line.again();
            s.checkLater();
        }
    }

    /** Guard mode, from a widget or a tile. */
    static void toggle(Context context) {
        CallService s = here;
        if (s != null && connected) s.line.tell("guard", "on", Widgets.guard(context) ? "false" : "true");
        else {
            check(context);
            android.widget.Toast.makeText(context, R.string.no_line, android.widget.Toast.LENGTH_LONG).show();
        }
    }

    /** GPS was switched on or off, or Android allows it now. */
    static void place(Context context) {
        CallService s = here;
        if (s == null) start(context, null);
        else s.main.post(() -> {
            s.stay();
            s.where.look();
        });
    }

    static Call now() {
        CallService s = here;
        return s == null ? null : s.call;
    }

    // -- the service -------------------------------------------------------------------------------------------------

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onCreate() {
        here = this;
        NotificationManager notes = getSystemService(NotificationManager.class);
        NotificationChannel quiet = new NotificationChannel("line", "Connected with home", NotificationManager.IMPORTANCE_MIN);
        NotificationChannel calls = new NotificationChannel("calls", "Calls", NotificationManager.IMPORTANCE_HIGH);
        calls.setSound(null, null);         // `Bell` rings
        calls.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        NotificationChannel missed = new NotificationChannel("missed", "Missed calls", NotificationManager.IMPORTANCE_DEFAULT);
        NotificationChannel says = new NotificationChannel("says", "What Cheddar tells you", NotificationManager.IMPORTANCE_HIGH);
        for (NotificationChannel one : new NotificationChannel[] {quiet, calls, missed, says}) notes.createNotificationChannel(one);
        PowerManager power = getSystemService(PowerManager.class);
        awake = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "cheddar:call");
        awake.setReferenceCounted(false);
        nearEar = power.newWakeLock(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK, "cheddar:ear");
        nearEar.setReferenceCounted(false);
        networks = new ConnectivityManager.NetworkCallback() {
            private Network last;

            @Override
            public void onAvailable(Network network) {
                Line now = line;
                if (now != null && !network.equals(last)) now.again();
                last = network;
            }
        };
        getSystemService(ConnectivityManager.class).registerDefaultNetworkCallback(networks);
        where = new Where(this, (event, more) -> line != null && line.tell(event, more));
        car = new Car((name, is, on) -> where.tellWithPlace("bluetooth", "name", name, "car", is ? "true" : "false", "on", on ? "true" : "false"));
        car.listen(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int number) {
        stay();
        if (line == null) connect();
        if (Where.on(this)) where.look();
        String what = intent == null || intent.getAction() == null ? "" : intent.getAction();
        if (what.equals(END)) end();
        if (what.equals(GUARD)) toggle(this);
        if (what.equals(SAY) && (!connected || !line.tell("say", "text", intent.getStringExtra("text")))) {
            check(this);
            android.widget.Toast.makeText(this, R.string.no_line, android.widget.Toast.LENGTH_LONG).show();
        }
        checkLater();
        return START_STICKY;
    }

    private void checkLater() {
        PendingIntent check = PendingIntent.getBroadcast(this, 0, new Intent(this, BootReceiver.class).setAction(CHECK), PendingIntent.FLAG_IMMUTABLE);
        getSystemService(AlarmManager.class).setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + CHECK_EVERY, check);
    }

    @Override
    public void onDestroy() {
        here = null;
        connected = false;
        where.stop();
        unregisterReceiver(car);
        finish("");
        if (line != null) line.end();
        getSystemService(ConnectivityManager.class).unregisterNetworkCallback(networks);
    }

    /** Android only lets something run all the time that says so in a notification. During a call it says that the microphone is used. */
    private void stay() {
        Call now = call;
        boolean talking = now != null && now.state == Call.TALKING;
        Notification.Builder note = new Notification.Builder(this, "line").setSmallIcon(R.drawable.phone).setOngoing(true)
                .setContentTitle(talking ? now.name : "Cheddar").setContentText(talking ? "You're on a call" : status).setContentIntent(screen(talking));
        int microphone = talking && Build.VERSION.SDK_INT >= 30 ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE : 0;
        if (Build.VERSION.SDK_INT < 29) {
            startForeground(STAYS, note.build());
            return;
        }
        int types = Build.VERSION.SDK_INT < 34 ? microphone : microphone | ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE;
        int place = Where.on(this) && Where.allowed(this) ? ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION : 0;
        try {
            startForeground(STAYS, note.build(), types | place);
        } catch (SecurityException e) {     // after a new start of the phone, without "all the time": then only once the app is open
            startForeground(STAYS, note.build(), types);
        }
    }

    private PendingIntent screen(boolean ofCall) {
        Intent open = new Intent(this, ofCall ? CallActivity.class : MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return PendingIntent.getActivity(this, ofCall ? 1 : 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    void connect() {
        if (line != null) line.end();
        SharedPreferences kept = kept(this);
        line = new Line(kept.getString("host", ""), kept.getString("key", ""), kept.getString("id", ""), Build.MODEL, "android", this);
        line.start();
    }

    /** Something for Cheddar, from a time without a connection. */
    static void keepForLater(Context context, String text) {
        org.json.JSONArray all = later(context);
        try {
            all.put(new JSONObject().put("text", text).put("at", String.valueOf(System.currentTimeMillis() / 1000)));
        } catch (org.json.JSONException e) {
            return;
        }
        kept(context).edit().putString("later", all.toString()).apply();
        if (here != null && connected) here.main.post(here::late);
    }

    static org.json.JSONArray later(Context context) {
        try {
            return new org.json.JSONArray(kept(context).getString("later", "[]"));
        } catch (org.json.JSONException e) {
            return new org.json.JSONArray();
        }
    }

    private void late() {
        org.json.JSONArray all = later(this), rest = new org.json.JSONArray();
        for (int i = 0; i < all.length(); i++) {
            JSONObject one = all.optJSONObject(i);
            if (one != null && (rest.length() > 0 || !line.tell("late", "text", one.optString("text"), "at", one.optString("at")))) rest.put(one);
        }
        if (all.length() > 0) kept(this).edit().putString("later", rest.toString()).apply();
    }

    private void show() {
        main.post(() -> {
            for (Runnable screen : screens) screen.run();
        });
    }

    // -- from Cheddar, on the thread of the line ---------------------------------------------------------------------

    @Override
    public void connected(boolean yes, String problem) {
        connected = yes;
        status = yes ? "Connected. This phone rings when Cheddar calls." : problem;
        main.post(() -> {
            if (yes && here == this) {
                where.connected();
                late();
            }
            if (!yes) broken();
            if (here == this && call == null) stay();
            show();
        });
    }

    @Override
    public String call() {
        Call now = call;
        return now == null || now.state == Call.RINGING ? null : now.id;
    }

    private final Runnable gaveUp = () -> finish("The connection broke off.");

    /** The line broke off. That happens to every phone now and then, so a call waits for it a little. */
    private void broken() {
        Call now = call;
        if (now == null || now.away) return;
        if (now.state == Call.RINGING) finish("The connection broke off.");     // it rings again when the line is back
        else {
            now.away = true;
            main.postDelayed(gaveUp, 20_000);
        }
    }

    private void back(Call now) {
        now.away = false;
        main.removeCallbacks(gaveUp);
    }

    @Override
    public void sound(byte[] data) {
        Sound now = sound;
        if (now != null) now.add(data);
    }

    @Override
    public void event(JSONObject what) {
        awake.acquire(60_000);      // or the phone goes back to sleep before it has rung
        main.post(() -> happened(what));
    }

    private void happened(JSONObject what) {
        String id = what.optString("id");
        Call now = call;
        switch (what.optString("event")) {
            case "ring":
                if (now != null || onThePhone()) {
                    line.tell("decline", "id", id);
                    return;
                }
                ring(new Call(id, what.optString("name"), what.optString("words"), what.optBoolean("loud"), Call.RINGING));
                break;
            case "calling":
                if (now == null) line.tell("end", "id", id);        // hung up already
                else {
                    now.id = id;
                    back(now);
                }
                break;
            case "talking":
                if (now != null && id.equals(now.id)) talk(now);
                break;
            case "stop":
                if (now != null && (id.isEmpty() || now.id.isEmpty() || id.equals(now.id))) finish(what.optString("text"));
                break;
            case "where":
                where.now();
                break;
            case "glance":
                Widgets.show(this, what);
                break;
            case "note":
                Notification.Builder said = new Notification.Builder(this, "says").setSmallIcon(R.drawable.phone).setAutoCancel(true).setContentTitle("Cheddar").setContentText(what.optString("text"))
                        .setStyle(new Notification.BigTextStyle().bigText(what.optString("text"))).setContentIntent(screen(false));
                getSystemService(NotificationManager.class).notify(what.optString("text"), SAYS, said.build());
                break;
            case "removed":
                kept(this).edit().remove("key").apply();
                status = "This phone was removed from Cheddar. Connect it again from Cheddar's page.";
                removed = true;
                finish("");
                stopSelf();
                break;
            default:
        }
        show();
    }

    /** Is there an ordinary phone call just now? */
    private boolean onThePhone() {
        android.media.AudioManager audio = getSystemService(android.media.AudioManager.class);
        return audio.getMode() == android.media.AudioManager.MODE_IN_CALL;
    }

    // -- a call ------------------------------------------------------------------------------------------------------

    private void ring(Call next) {
        call = next;
        awake.acquire(90_000);
        bell = new Bell(this, next.loud);
        PendingIntent end = PendingIntent.getService(this, 2, new Intent(this, CallService.class).setAction(END), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent answer = PendingIntent.getActivity(this, 3, new Intent(this, CallActivity.class).setAction(ANSWER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE);
        String words = next.words.isEmpty() ? "is calling you" : next.words;
        Notification.Builder note = new Notification.Builder(this, "calls").setSmallIcon(R.drawable.phone).setContentTitle(next.name).setContentText(words).setOngoing(true)
                .setCategory(Notification.CATEGORY_CALL).setVisibility(Notification.VISIBILITY_PUBLIC).setContentIntent(screen(true)).setFullScreenIntent(screen(true), true);
        if (Build.VERSION.SDK_INT >= 31) {
            note.setStyle(Notification.CallStyle.forIncomingCall(new Person.Builder().setName(next.name).setImportant(true).build(), end, answer));
        } else {
            note.addAction(new Notification.Action.Builder(null, "Decline", end).build()).addAction(new Notification.Action.Builder(null, "Answer", answer).build());
        }
        Notification shown = note.build();
        getSystemService(NotificationManager.class).notify(RINGS, shown);
        main.postDelayed(() -> light(next, shown, 5), DARK);
    }

    /** Android opens the call over the lock screen by itself. Now and then it doesn't, when it is busy: then it rings in the dark, so ask again. */
    private void light(Call ringing, Notification shown, int times) {
        if (call != ringing || ringing.state != Call.RINGING || times == 0 || getSystemService(PowerManager.class).isInteractive()) return;
        android.util.Log.i("Cheddar", "the screen is still dark, so I ask again");
        NotificationManager notes = getSystemService(NotificationManager.class);
        notes.cancel(RINGS);        // a changed one doesn't open the screen, only a new one
        main.postDelayed(() -> {
            if (call != ringing || ringing.state != Call.RINGING) return;
            notes.notify(RINGS, shown);
            main.postDelayed(() -> light(ringing, shown, times - 1), DARK);
        }, 300);
    }

    private void quiet() {
        if (bell != null) bell.close();
        bell = null;
        getSystemService(NotificationManager.class).cancel(RINGS);
    }

    void dial(String to, String name) {
        if (call != null || to == null) return;
        call = new Call("", name == null ? "Cheddar" : name, "", false, Call.CALLING);
        start(this, null);
        if (!line.tell("dial", "to", to)) finish("I can't reach Cheddar. Is Tailscale on?");
        show();
    }

    /** Somebody pressed Answer. The screen of the call is open now, so the microphone may be used from here on. */
    void answer() {
        Call now = call;
        if (now == null || now.state != Call.RINGING) return;
        quiet();
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return;     // the screen asks for it, and comes back
        now.state = Call.CONNECTING;
        start(this, null);      // from the open screen, so that Android lets the service use the microphone later on
        line.tell("answer", "id", now.id);
        show();
    }

    private void talk(Call now) {
        back(now);
        if (now.state == Call.TALKING) {        // it goes on after a break
            line.talking(true);
            return;
        }
        now.state = Call.TALKING;
        now.since = SystemClock.elapsedRealtime();
        try {
            stay();
            sound = new Sound(this, block -> line.sound(block));
        } catch (RuntimeException e) {      // no permission, or another app has the microphone
            android.util.Log.w("Cheddar", "no sound", e);
            line.tell("end", "id", now.id);
            finish("I can't use the microphone. " + (e instanceof IllegalStateException ? e.getMessage() : "Allow it in the app's settings."));
            return;
        }
        line.talking(true);
        awake.acquire(6 * 3600_000L);
        nearEar.acquire(6 * 3600_000L);
        main.postDelayed(this::ping, 4000);
    }

    private void ping() {
        Call now = call;
        if (now == null || now.state != Call.TALKING) return;
        line.tell("ping");
        main.postDelayed(this::ping, 4000);
    }

    void mute(boolean yes) {
        Call now = call;
        if (now == null || sound == null) return;
        now.muted = sound.muted = yes;
    }

    void loud(boolean yes) {
        Call now = call;
        if (now == null || sound == null) return;
        now.speaker = yes;
        sound.loud(yes);
        if (yes) nearEar.release();
        else nearEar.acquire(6 * 3600_000L);
    }

    /** Decline or hang up. */
    void end() {
        Call now = call;
        if (now == null) return;
        if (!now.id.isEmpty()) line.tell(now.state == Call.RINGING ? "decline" : "end", "id", now.id);
        now.end = "Call ended.";
        finish("");
    }

    private void finish(String words) {
        quiet();
        Call now = call;
        if (now == null) return;
        android.util.Log.i("Cheddar", "a call is over, state " + now.state + ". " + words);
        boolean missed = now.state == Call.RINGING && now.end.isEmpty() && words.isEmpty() && !now.loud;
        call = null;
        main.removeCallbacks(gaveUp);
        now.end = words.isEmpty() ? "Call ended." : words;
        now.state = Call.OVER;
        if (sound != null) sound.close();
        sound = null;
        if (line != null) line.talking(false);
        if (nearEar.isHeld()) nearEar.release();
        if (awake.isHeld()) awake.release();
        if (missed) {
            Notification.Builder note = new Notification.Builder(this, "missed").setSmallIcon(R.drawable.phone).setAutoCancel(true).setContentTitle("Missed call from " + now.name)
                    .setContentText(now.words).setContentIntent(screen(false));
            getSystemService(NotificationManager.class).notify(MISSED, note.build());
        }
        if (here == this) stay();
        show();
    }
}
