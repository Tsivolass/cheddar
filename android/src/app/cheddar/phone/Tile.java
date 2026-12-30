package app.cheddar.phone;

import android.content.ComponentName;
import android.content.Context;
import android.service.quicksettings.TileService;

/** Guard mode among the quick settings, above the notifications. */
public final class Tile extends TileService {
    static void look(Context context) {
        requestListeningState(context, new ComponentName(context, Tile.class));
    }

    @Override
    public void onStartListening() {
        android.service.quicksettings.Tile tile = getQsTile();
        if (tile == null) return;
        boolean on = Widgets.guard(this);
        tile.setState(on ? android.service.quicksettings.Tile.STATE_ACTIVE : android.service.quicksettings.Tile.STATE_INACTIVE);
        tile.setLabel(getString(on ? R.string.guard_on : R.string.guard_off));
        tile.updateTile();
    }

    @Override
    public void onClick() {
        CallService service = CallService.here;
        if (isLocked()) unlockAndRun(this::press);      // or whoever holds the phone could switch it off
        else if (service != null) press();
    }

    private void press() {
        CallService.toggle(this);
    }
}
