package app.cheddar.phone;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** After the phone was started, or the app was updated: hold the line again. And every quarter of an hour: is it still good? */
public final class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        CallService.check(context);
    }
}
