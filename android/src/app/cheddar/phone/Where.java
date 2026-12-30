package app.cheddar.phone;

import android.Manifest;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.location.LocationRequest;
import android.os.Build;
import android.os.Bundle;
import android.os.Looper;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.Locale;

/**
 * Tells Cheddar at home where this phone is, if the person switched that on. Often and exactly on the way, seldom and roughly in one place.
 * What couldn't be told for want of a network is told later, so that a trip is timed right.
 */
final class Where implements LocationListener {
    interface Teller {
        boolean tell(String event, String... more);
    }

    private static final long MOVING = 45_000, STAYING = 180_000, SETTLED = 6 * 60_000;
    private static final int MOST = 400;

    private final Context context;
    private final Teller teller;
    private final Deque<String[]> waiting = new ArrayDeque<>();
    private Location anchor, last;
    private long since;
    private boolean moving = true, running;

    Where(Context context, Teller teller) {
        this.context = context;
        this.teller = teller;
    }

    static boolean on(Context context) {
        return CallService.kept(context).getBoolean("gps", false);
    }

    static boolean allowed(Context context) {
        return context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    static boolean always(Context context) {
        return allowed(context) && (Build.VERSION.SDK_INT < 29 || context.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED);
    }

    static void keep(Context context, boolean on) {
        SharedPreferences.Editor kept = CallService.kept(context).edit();
        kept.putBoolean("gps", on).apply();
    }

    /** Start or stop, as it is switched. Has to be called on the main thread, like everything here. */
    void look() {
        boolean wanted = on(context) && allowed(context);
        teller.tell("gps", "on", wanted ? "true" : "false");
        if (!wanted) {
            stop();
            waiting.clear();
            last = null;
        } else if (!running) {
            listen();
        }
    }

    void stop() {
        if (running) context.getSystemService(LocationManager.class).removeUpdates(this);
        running = false;
    }

    /** There is a line again. */
    void connected() {
        look();
        while (!waiting.isEmpty() && teller.tell("where", waiting.peek())) waiting.poll();
        now();
    }

    /** Cheddar asks where this phone is now. */
    void now() {
        if (!running) return;
        LocationManager places = context.getSystemService(LocationManager.class);
        try {
            if (Build.VERSION.SDK_INT >= 30) {
                places.getCurrentLocation(provider(places), null, context.getMainExecutor(), found -> {
                    if (found != null && running) onLocationChanged(found);
                });
            } else if (last != null) {
                send(last);
            }
        } catch (SecurityException | IllegalArgumentException e) {
            android.util.Log.w("Cheddar", "no position: " + e.getClass().getSimpleName());
        }
    }

    private static String provider(LocationManager places) {
        if (Build.VERSION.SDK_INT >= 31 && places.hasProvider(LocationManager.FUSED_PROVIDER)) return LocationManager.FUSED_PROVIDER;
        return places.isProviderEnabled(LocationManager.GPS_PROVIDER) ? LocationManager.GPS_PROVIDER : LocationManager.NETWORK_PROVIDER;
    }

    private void listen() {
        LocationManager places = context.getSystemService(LocationManager.class);
        long every = moving ? MOVING : STAYING;
        try {
            places.removeUpdates(this);
            String provider = provider(places);
            if (Build.VERSION.SDK_INT >= 31) {
                LocationRequest how = new LocationRequest.Builder(every).setQuality(moving ? LocationRequest.QUALITY_HIGH_ACCURACY : LocationRequest.QUALITY_BALANCED_POWER_ACCURACY).build();
                places.requestLocationUpdates(provider, how, context.getMainExecutor(), this);
            } else {
                places.requestLocationUpdates(provider, every, 0, this, Looper.getMainLooper());
                // Indoors there is no GPS, and Wi-Fi says roughly where this is.
                if (provider.equals(LocationManager.GPS_PROVIDER) && places.getAllProviders().contains(LocationManager.NETWORK_PROVIDER))
                    places.requestLocationUpdates(LocationManager.NETWORK_PROVIDER, STAYING, 0, this, Looper.getMainLooper());
            }
            running = true;
        } catch (SecurityException | IllegalArgumentException e) {
            android.util.Log.w("Cheddar", "no positions: " + e.getClass().getSimpleName());
            running = false;
        }
    }

    @Override
    public void onLocationChanged(Location found) {
        if (last != null && found.getTime() <= last.getTime()) return;
        last = found;
        if (anchor == null || found.distanceTo(anchor) > 100 + found.getAccuracy()) {
            anchor = found;
            since = found.getTime();
        }
        boolean moves = found.getTime() - since < SETTLED;
        if (moves != moving) {
            moving = moves;
            listen();
        }
        send(found);
    }

    private void send(Location found) {
        String[] what = {"lat", String.format(Locale.ROOT, "%.5f", found.getLatitude()), "lon", String.format(Locale.ROOT, "%.5f", found.getLongitude()),
                "accuracy", String.format(Locale.ROOT, "%.0f", found.hasAccuracy() ? found.getAccuracy() : 100f), "at", String.format(Locale.ROOT, "%.0f", found.getTime() / 1000.0)};
        if (waiting.isEmpty() && teller.tell("where", what)) return;
        waiting.add(what);
        if (waiting.size() > MOST) waiting.poll();
    }

    // Older Androids call these, and end the app if they aren't there.
    @Override
    public void onStatusChanged(String provider, int status, Bundle more) {
    }

    @Override
    public void onProviderEnabled(String provider) {
    }

    @Override
    public void onProviderDisabled(String provider) {
    }
}
