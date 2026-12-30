package app.cheddar.phone;

import java.util.regex.Pattern;

/** Which address the app connects with. */
final class Pairing {
    private static final Pattern NAME = Pattern.compile("[a-z0-9-]{1,63}(\\.[a-z0-9-]{1,63})+");
    private static final Pattern EMULATOR = Pattern.compile("10\\.0\\.2\\.2:\\d{2,5}");
    private static final Pattern KEY = Pattern.compile("[A-Za-z0-9_-]{16,128}");

    private Pairing() {
    }

    static boolean good(String host, String key) {
        return host != null && key != null && KEY.matcher(key).matches() && (EMULATOR.matcher(host).matches() || NAME.matcher(host).matches());
    }

    /** An emulator reaches the computer that it runs on without https. Everything else is always https. */
    static boolean plain(String host) {
        return EMULATOR.matcher(host).matches();
    }

    static String address(String host) {
        return (plain(host) ? "http://" : "https://") + host;
    }
}
