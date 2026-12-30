package app.cheddar.phone;

import android.Manifest;
import android.bluetooth.BluetoothClass;
import android.bluetooth.BluetoothDevice;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.os.Build;

/** Hears when this phone connects with a Bluetooth device and when it leaves it: for the car, that is where it was parked. */
final class Car extends BroadcastReceiver {
    interface Listener {
        void device(String name, boolean car, boolean on);
    }

    private final Listener listener;

    Car(Listener listener) {
        this.listener = listener;
    }

    static boolean allowed(Context context) {
        return Build.VERSION.SDK_INT < 31 || context.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
    }

    void listen(Context context) {
        IntentFilter what = new IntentFilter(BluetoothDevice.ACTION_ACL_CONNECTED);
        what.addAction(BluetoothDevice.ACTION_ACL_DISCONNECTED);
        context.registerReceiver(this, what);       // only Android itself can send these
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onReceive(Context context, Intent intent) {
        BluetoothDevice device = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
        if (device == null || !allowed(context)) return;
        try {
            String name = device.getName();
            BluetoothClass sort = device.getBluetoothClass();
            boolean car = sort != null && (sort.getDeviceClass() == BluetoothClass.Device.AUDIO_VIDEO_CAR_AUDIO || sort.getDeviceClass() == BluetoothClass.Device.AUDIO_VIDEO_HANDSFREE);
            boolean sound = sort != null && sort.getMajorDeviceClass() == BluetoothClass.Device.Major.AUDIO_VIDEO;
            if (name != null && !name.isEmpty() && sound) listener.device(name, car, BluetoothDevice.ACTION_ACL_CONNECTED.equals(intent.getAction()));
        } catch (SecurityException e) {
            // it was taken back just now
        }
    }
}
