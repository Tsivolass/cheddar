package app.cheddar.phone;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.VibrationEffect;
import android.os.Vibrator;
import java.io.IOException;

/** The ringing. With the phone's own ringtone, or as loud as it can if somebody is looking for the phone. */
final class Bell {
    private final AudioManager audio;
    private final Vibrator vibrator;
    private MediaPlayer player;
    private int before = -1;

    Bell(Context context, boolean loud) {
        audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        vibrator = (Vibrator) context.getSystemService(Context.VIBRATOR_SERVICE);
        int mode = audio.getRingerMode();
        AudioAttributes how = new AudioAttributes.Builder().setUsage(loud ? AudioAttributes.USAGE_ALARM : AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build();
        if (loud) {
            before = audio.getStreamVolume(AudioManager.STREAM_ALARM);
            audio.setStreamVolume(AudioManager.STREAM_ALARM, audio.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0);
        }
        if (loud || mode == AudioManager.RINGER_MODE_NORMAL) {
            if (!play(context, RingtoneManager.getActualDefaultRingtoneUri(context, RingtoneManager.TYPE_RINGTONE), how))
                play(context, RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM), how);
        }
        if (vibrator != null && (loud || mode != AudioManager.RINGER_MODE_SILENT))
            vibrator.vibrate(VibrationEffect.createWaveform(new long[] {0, 800, 1200}, 0), how);
    }

    private boolean play(Context context, Uri what, AudioAttributes how) {
        if (what == null) return false;
        MediaPlayer found = new MediaPlayer();
        try {
            found.setAudioAttributes(how);
            found.setDataSource(context, what);
            found.setLooping(true);
            found.prepare();
            found.start();
            player = found;
            return true;
        } catch (IOException | RuntimeException e) {    // a ringtone on a card that is gone
            found.release();
            return false;
        }
    }

    void close() {
        if (player != null) player.release();
        player = null;
        if (vibrator != null) vibrator.cancel();
        if (before >= 0) audio.setStreamVolume(AudioManager.STREAM_ALARM, before, 0);
        before = -1;
    }
}
