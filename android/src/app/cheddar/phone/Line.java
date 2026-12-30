package app.cheddar.phone;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * The line to Cheddar: a WebSocket that is made anew whenever it breaks. The other side is cheddar/handset.py.
 * Nothing in here belongs to Android, so it can be tried on any computer. But Android ends an app whose main thread touches the network, and
 * buttons are pressed there. So everything is written, and closed, on a thread of its own.
 */
final class Line extends Thread {
    interface Ears {
        void event(JSONObject what);
        void sound(byte[] data);
        /** `problem` is a sentence if there is no line. */
        void connected(boolean yes, String problem);
        /** The call that this phone is in, or null. Cheddar lets it go on when the line is back. */
        String call();
    }

    private static final int CALM = 300_000, TALKING = 9_000;      // Cheddar says something every two minutes, and every few seconds on a call
    private static final int LONGEST = 1 << 16, MOST_WAIT = 120_000;
    private static final int BEHIND = 25;       // a second of sound that couldn't leave yet: what is said after that is left out

    private final String host, key, id, name, app;
    private final int port;
    private final boolean plain;
    private final Ears ears;
    private final SecureRandom random = new SecureRandom();
    private final ThreadPoolExecutor writer = new ThreadPoolExecutor(1, 1, 5, TimeUnit.SECONDS, new LinkedBlockingQueue<>(), work -> {
        Thread thread = new Thread(work, "line out");
        thread.setDaemon(true);
        return thread;
    });
    private volatile Socket socket;
    private volatile boolean stopped, open;
    private volatile long heard;
    private OutputStream out;
    private long wait = 1000;

    Line(String host, String key, String id, String name, String app, Ears ears) {
        super("line");
        // An emulator calls the computer that it runs on 10.0.2.2, and there Cheddar is without https. Everything else is always https.
        plain = host.startsWith("10.0.2.2:") || host.startsWith("127.0.0.1:");
        int colon = host.indexOf(':');
        this.host = colon < 0 ? host : host.substring(0, colon);
        this.port = colon < 0 ? 443 : Integer.parseInt(host.substring(colon + 1));
        this.key = key;
        this.id = id;
        this.name = name;
        this.app = app;
        this.ears = ears;
        setDaemon(true);
        writer.allowCoreThreadTimeOut(true);
    }

    @Override
    public void run() {
        while (!stopped) {
            String problem = "I can't reach Cheddar. Is Tailscale on, here and at home?";
            try {
                DataInputStream in = connect();
                listen(in);
            } catch (Refused e) {
                problem = e.getMessage();
                wait = MOST_WAIT;
            } catch (IOException | RuntimeException e) {
                // the network changed, or Cheddar was closed
            }
            open = false;
            close(socket);
            if (stopped) return;
            ears.connected(false, problem);
            if (ears.call() != null) wait = Math.min(wait, 1000);
            synchronized (this) {
                try {
                    if (wait > 0) wait(wait);
                } catch (InterruptedException e) {
                    return;
                }
            }
            wait = Math.min(MOST_WAIT, wait * 2);
        }
    }

    /** Is it open, and was something heard lately? */
    boolean alive() {
        return open && now() - heard < CALM;
    }

    /** Try now, instead of when the time has come: there is a network again. */
    void again() {
        wait = 1000;
        Socket old = socket;
        Thread closing = new Thread(() -> close(old), "line off");      // not after what is still being written: that may be stuck
        closing.setDaemon(true);
        closing.start();
        synchronized (this) {
            notifyAll();
        }
    }

    void end() {
        stopped = true;
        again();
    }

    /** During a call, silence is noticed much sooner. */
    void talking(boolean yes) {
        try {
            Socket s = socket;
            if (s != null) s.setSoTimeout(yes ? TALKING : CALM);
        } catch (IOException e) {
            // it is closed, and `run` knows
        }
    }

    boolean tell(String event, String... more) {
        try {
            JSONObject what = new JSONObject().put("event", event);
            for (int i = 0; i < more.length; i += 2) what.put(more[i], more[i + 1]);
            return send(1, what.toString().getBytes(StandardCharsets.UTF_8));
        } catch (JSONException e) {
            return false;
        }
    }

    boolean sound(byte[] data) {
        return send(2, data);
    }

    // -- the WebSocket itself ----------------------------------------------------------------------------------------

    private static final class Refused extends IOException {
        Refused(String words) {
            super(words);
        }
    }

    private static long now() {
        return System.nanoTime() / 1_000_000;
    }

    private DataInputStream connect() throws IOException {
        Socket s = new Socket();
        socket = s;
        if (stopped) throw new IOException("stopped");
        s.connect(new InetSocketAddress(host, port), ears.call() == null ? 15_000 : 5_000);
        s.setTcpNoDelay(true);
        s.setKeepAlive(true);
        s.setSoTimeout(20_000);
        if (!plain) {
            SSLSocket safe = (SSLSocket) ((SSLSocketFactory) SSLSocketFactory.getDefault()).createSocket(s, host, port, true);
            SSLParameters how = safe.getSSLParameters();
            how.setEndpointIdentificationAlgorithm("HTTPS");        // without this, any valid certificate would do
            safe.setSSLParameters(how);
            safe.startHandshake();
            socket = s = safe;
        }
        byte[] nonce = new byte[16];
        random.nextBytes(nonce);
        String mine = Base64.getEncoder().encodeToString(nonce);
        OutputStream to = s.getOutputStream();
        to.write(("GET /api/line HTTP/1.1\r\nHost: " + host + (plain ? ":" + port : "") + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                + "Sec-WebSocket-Key: " + mine + "\r\nCookie: key=" + key + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
        to.flush();
        DataInputStream in = new DataInputStream(new BufferedInputStream(s.getInputStream()));
        String status = line(in), accept = "";
        for (String head; !(head = line(in)).isEmpty(); )
            if (head.toLowerCase(java.util.Locale.ROOT).startsWith("sec-websocket-accept:")) accept = head.substring(21).trim();
        if (status.contains(" 403")) throw new Refused("Cheddar doesn't know this key any more. Connect the app again from Cheddar's page.");
        if (status.contains(" 404")) throw new Refused("That Cheddar is too old for the app. Update it first.");
        if (!status.contains(" 101") || !accept.equals(answerTo(mine))) throw new IOException("no line");
        s.setSoTimeout(CALM);
        synchronized (random) {
            out = to;
        }
        heard = now();
        open = true;
        String call = ears.call();
        if (call == null) tell("hello", "id", id, "name", name, "app", app, "stays", "yes");
        else tell("hello", "id", id, "name", name, "app", app, "stays", "yes", "call", call);
        return in;
    }

    private static String answerTo(String mine) {
        try {
            byte[] sum = MessageDigest.getInstance("SHA-1").digest((mine + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").getBytes(StandardCharsets.US_ASCII));
            return Base64.getEncoder().encodeToString(sum);
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static String line(DataInputStream in) throws IOException {
        StringBuilder found = new StringBuilder();
        for (int c; (c = in.read()) != '\n'; ) {
            if (c < 0) throw new EOFException();
            if (found.length() > 8000) throw new IOException("too long");
            if (c != '\r') found.append((char) c);
        }
        return found.toString();
    }

    private void listen(DataInputStream in) throws IOException {
        byte[] whole = new byte[0];
        int kind = 0;
        while (true) {
            int first = in.readUnsignedByte();
            long size = in.readUnsignedByte();
            if ((first & 0x70) != 0 || size > 127) throw new IOException("not a WebSocket");
            if (size == 126) size = in.readUnsignedShort();
            else if (size == 127) size = in.readLong();
            if (size < 0 || size + whole.length > LONGEST) throw new IOException("too long");
            byte[] data = new byte[(int) size];
            in.readFully(data);
            heard = now();
            int code = first & 15;
            if (code == 8) return;
            if (code == 9) send(10, data);
            if (code > 2) continue;
            if (code != 0) kind = code;
            if (whole.length > 0) {
                byte[] both = java.util.Arrays.copyOf(whole, whole.length + data.length);
                System.arraycopy(data, 0, both, whole.length, data.length);
                data = both;
            }
            whole = data;
            if ((first & 0x80) == 0) continue;
            whole = new byte[0];
            if (kind == 2) ears.sound(data);
            else happened(new String(data, StandardCharsets.UTF_8));
        }
    }

    private void happened(String said) {
        JSONObject what;
        try {
            what = new JSONObject(said);
        } catch (JSONException e) {
            return;
        }
        if (what.optString("event").equals("welcome")) {
            wait = 1000;
            ears.connected(true, "");
        } else if (what.optString("event").equals("removed")) {
            stopped = true;
        } else if (what.optString("event").equals("ping")) {
            tell("ping");       // so that both sides know that it still works
            return;
        }
        ears.event(what);
    }

    /** Returns false if there is no line. If it breaks while this is on its way, `run` notices. */
    private boolean send(int kind, byte[] data) {
        int size = data.length, at = size < 126 ? 2 : 4;
        byte[] frame = new byte[at + 4 + size], mask = new byte[4];
        synchronized (random) {
            if (!open || size > 65535) return false;
            if (kind == 2 && writer.getQueue().size() > BEHIND) return true;
            random.nextBytes(mask);
            frame[0] = (byte) (0x80 | kind);
            frame[1] = (byte) (0x80 | (size < 126 ? size : 126));
            if (size > 125) {
                frame[2] = (byte) (size >> 8);
                frame[3] = (byte) size;
            }
            System.arraycopy(mask, 0, frame, at, 4);
            for (int i = 0; i < size; i++) frame[at + 4 + i] = (byte) (data[i] ^ mask[i & 3]);
            OutputStream to = out;
            Socket s = socket;
            writer.execute(() -> {
                try {
                    to.write(frame);
                    to.flush();
                } catch (IOException e) {
                    close(s);       // `run` notices and connects anew
                }
            });
            return true;
        }
    }

    private static void close(Socket s) {
        try {
            if (s != null) s.close();
        } catch (IOException e) {
            // closed is closed
        }
    }
}
