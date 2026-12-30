package app.cheddar.phone;

import android.annotation.SuppressLint;
import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioTrack;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.NoiseSuppressor;
import android.os.Build;
import java.util.ArrayDeque;

/** The microphone and the speaker during a call: 16-bit mono at 16 kHz, both ways. The phone takes the echo out by itself. */
final class Sound {
    interface To {
        void hear(byte[] block);
    }

    private static final int RATE = 16_000, BLOCK = 640 * 2;                    // 40 ms
    private static final int START = RATE * 2 / 10, MOST = RATE * 2 / 2;        // bytes to have before it plays, and at most: then the oldest go

    private final AudioManager audio;
    private final ArrayDeque<byte[]> waiting = new ArrayDeque<>();
    private int count;
    private volatile boolean on = true;
    volatile boolean muted;

    @SuppressLint("MissingPermission")      // whoever makes one has asked
    Sound(Context context, To to) {
        audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        audio.setMode(AudioManager.MODE_IN_COMMUNICATION);
        int least = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        AudioRecord microphone = new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                Math.max(least, BLOCK * 8));
        if (microphone.getState() != AudioRecord.STATE_INITIALIZED) {
            microphone.release();
            audio.setMode(AudioManager.MODE_NORMAL);
            throw new IllegalStateException("The microphone can't be used just now.");
        }
        AudioTrack speaker = new AudioTrack.Builder()
                .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .setAudioFormat(new AudioFormat.Builder().setSampleRate(RATE).setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setBufferSizeInBytes(Math.max(AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT), BLOCK * 2))
                .setTransferMode(AudioTrack.MODE_STREAM).build();
        near();
        new Thread(() -> listen(microphone, to), "microphone").start();
        new Thread(() -> play(speaker), "speaker").start();
    }

    private void listen(AudioRecord microphone, To to) {
        android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
        AcousticEchoCanceler echo = AcousticEchoCanceler.isAvailable() ? AcousticEchoCanceler.create(microphone.getAudioSessionId()) : null;
        NoiseSuppressor noise = NoiseSuppressor.isAvailable() ? NoiseSuppressor.create(microphone.getAudioSessionId()) : null;
        if (echo != null) echo.setEnabled(true);
        if (noise != null) noise.setEnabled(true);
        try {
            microphone.startRecording();
            byte[] block = new byte[BLOCK];
            while (on) {
                int read = microphone.read(block, 0, BLOCK);
                if (read < 0) return;
                if (read == BLOCK && !muted) to.hear(block);
            }
        } catch (IllegalStateException e) {
            // another app took it
        } finally {
            if (echo != null) echo.release();
            if (noise != null) noise.release();
            microphone.release();
        }
    }

    /** What arrives comes in fits and starts, so a little of it is kept in store. */
    void add(byte[] data) {
        synchronized (waiting) {
            waiting.add(data);
            count += data.length;
            while (count > MOST) count -= waiting.remove().length;
            waiting.notifyAll();
        }
    }

    private void play(AudioTrack speaker) {
        android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO);
        boolean flowing = false;
        try {
            speaker.play();
            while (on) {
                byte[] next;
                synchronized (waiting) {
                    if (count == 0) flowing = false;
                    if (!flowing && count < START) {
                        waiting.wait(100);
                        if (count < START) continue;
                    }
                    flowing = true;
                    next = waiting.remove();
                    count -= next.length;
                }
                speaker.write(next, 0, next.length & ~1);
            }
        } catch (InterruptedException | IllegalStateException e) {
            // it is over
        } finally {
            speaker.release();
        }
    }

    /** Out loud, or at the ear (or in the headset, if there is one). */
    void loud(boolean yes) {
        if (Build.VERSION.SDK_INT < 31) {
            audio.setSpeakerphoneOn(yes);
            return;
        }
        if (!yes) {
            near();
            return;
        }
        for (AudioDeviceInfo device : audio.getAvailableCommunicationDevices())
            if (device.getType() == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) audio.setCommunicationDevice(device);
    }

    /** A wireless headset if one is there, or whatever Android finds right. */
    private void near() {
        if (Build.VERSION.SDK_INT < 31) return;
        audio.clearCommunicationDevice();
        for (AudioDeviceInfo device : audio.getAvailableCommunicationDevices())
            if (device.getType() == AudioDeviceInfo.TYPE_BLUETOOTH_SCO || device.getType() == AudioDeviceInfo.TYPE_BLE_HEADSET) audio.setCommunicationDevice(device);
    }

    void close() {
        on = false;
        synchronized (waiting) {
            waiting.notifyAll();
        }
        if (Build.VERSION.SDK_INT < 31) audio.setSpeakerphoneOn(false);
        else audio.clearCommunicationDevice();
        audio.setMode(AudioManager.MODE_NORMAL);
    }
}
