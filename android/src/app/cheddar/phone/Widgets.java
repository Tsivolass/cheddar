package app.cheddar.phone;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.widget.RemoteViews;
import org.json.JSONObject;

/** What stands on the home screen. Cheddar tells what it shows over the line, so it never asks by itself and costs no battery. */
public final class Widgets {
    private static final Class<?>[] ALL = {Talk.class, Guard.class, Photo.class, Overview.class, Shopping.class, Mine.class};

    private Widgets() {
    }

    /** Something changed at home. */
    static void show(Context context, JSONObject what) {
        CallService.kept(context).edit().putBoolean("guard", what.optBoolean("guard")).putString("home", what.optString("home")).putString("next", what.optString("next"))
                .putString("list", what.optString("list")).putString("buttons", what.optString("buttons")).apply();
        show(context);
    }

    static void show(Context context) {
        AppWidgetManager all = AppWidgetManager.getInstance(context);
        for (Class<?> one : ALL)
            for (int id : all.getAppWidgetIds(new ComponentName(context, one))) all.updateAppWidget(id, look(context, one));
        Tile.look(context);
    }

    static boolean guard(Context context) {
        return CallService.kept(context).getBoolean("guard", false);
    }

    private static PendingIntent open(Context context, String action, int number) {
        Intent open = new Intent(context, MainActivity.class).setAction(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return PendingIntent.getActivity(context, number, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    static PendingIntent toggle(Context context) {
        return PendingIntent.getForegroundService(context, 13, new Intent(context, CallService.class).setAction(CallService.GUARD), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private static RemoteViews look(Context context, Class<?> which) {
        SharedPreferences kept = CallService.kept(context);
        boolean guard = guard(context);
        String word = context.getString(guard ? R.string.guard_on : R.string.guard_off);
        PendingIntent talk = open(context, MainActivity.TALK, 11), photo = open(context, MainActivity.PHOTO, 12);
        if (which == Overview.class) {
            RemoteViews view = new RemoteViews(context.getPackageName(), R.layout.overview);
            view.setTextViewText(R.id.home, kept.getString("home", "").isEmpty() ? "Cheddar" : kept.getString("home", ""));
            view.setTextViewText(R.id.next, kept.getString("next", ""));
            view.setTextViewText(R.id.guard, word);
            view.setInt(R.id.guard, "setBackgroundResource", guard ? R.drawable.widget_dark : R.drawable.widget_hole);
            view.setTextColor(R.id.guard, context.getColor(guard ? R.color.cream : R.color.deep));
            view.setOnClickPendingIntent(R.id.talk, talk);
            view.setOnClickPendingIntent(R.id.photo, photo);
            view.setOnClickPendingIntent(R.id.guard, toggle(context));
            view.setOnClickPendingIntent(R.id.overview, open(context, Intent.ACTION_MAIN, 10));
            return view;
        }
        if (which == Shopping.class) {
            RemoteViews view = new RemoteViews(context.getPackageName(), R.layout.shopping);
            String list = kept.getString("list", "");
            view.setTextViewText(R.id.list, list.isEmpty() ? context.getString(R.string.nothing_to_buy) : list);
            view.setOnClickPendingIntent(R.id.shopping, open(context, Intent.ACTION_MAIN, 10));
            return view;
        }
        if (which == Mine.class) {
            RemoteViews view = new RemoteViews(context.getPackageName(), R.layout.mine);
            String[] said = kept.getString("buttons", "").split("\n");
            view.setViewVisibility(R.id.more, said.length > 2 ? android.view.View.VISIBLE : android.view.View.GONE);
            int[] places = {R.id.one, R.id.two, R.id.three, R.id.four};
            for (int i = 0; i < places.length; i++) {
                String words = i < said.length ? said[i] : "";
                view.setTextViewText(places[i], words);
                view.setViewVisibility(places[i], words.isEmpty() ? android.view.View.GONE : android.view.View.VISIBLE);
                Intent press = new Intent(context, CallService.class).setAction(CallService.SAY).putExtra("text", words);
                view.setOnClickPendingIntent(places[i], PendingIntent.getForegroundService(context, 20 + i, press, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
            }
            return view;
        }
        RemoteViews view = new RemoteViews(context.getPackageName(), R.layout.widget);
        boolean dark = which == Talk.class || which == Guard.class && guard;
        view.setTextViewText(R.id.word, which == Talk.class ? context.getString(R.string.talk) : which == Photo.class ? context.getString(R.string.whats_that) : word);
        view.setImageViewResource(R.id.sign, which == Talk.class ? R.drawable.sign_talk : which == Photo.class ? R.drawable.sign_photo : R.drawable.sign_guard);
        view.setInt(R.id.sign, "setColorFilter", context.getColor(dark ? R.color.cream : R.color.deep));
        view.setTextColor(R.id.word, context.getColor(dark ? R.color.cream : R.color.deep));
        view.setInt(R.id.widget, "setBackgroundResource", dark ? R.drawable.widget_dark : R.drawable.widget_rind);
        view.setOnClickPendingIntent(R.id.widget, which == Talk.class ? talk : which == Photo.class ? photo : toggle(context));
        return view;
    }

    /** Offer to put one on the home screen. False if this phone's home screen can't. */
    static boolean offer(Context context, String which) {
        Class<?> one = "talk".equals(which) ? Talk.class : "guard".equals(which) ? Guard.class : "photo".equals(which) ? Photo.class : "shopping".equals(which) ? Shopping.class : "mine".equals(which) ? Mine.class : Overview.class;
        AppWidgetManager all = AppWidgetManager.getInstance(context);
        return all.isRequestPinAppWidgetSupported() && all.requestPinAppWidget(new ComponentName(context, one), null, null);
    }

    abstract static class One extends AppWidgetProvider {
        @Override
        public void onUpdate(Context context, AppWidgetManager all, int[] ids) {
            for (int id : ids) all.updateAppWidget(id, look(context, getClass()));
            CallService.check(context);
        }
    }

    public static final class Talk extends One {
    }

    public static final class Guard extends One {
    }

    public static final class Photo extends One {
    }

    public static final class Overview extends One {
    }

    public static final class Shopping extends One {
    }

    public static final class Mine extends One {
    }
}
