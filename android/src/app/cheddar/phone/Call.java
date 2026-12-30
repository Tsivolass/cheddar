package app.cheddar.phone;

/** One call, as the screen and the service see it. */
final class Call {
    static final int RINGING = 0, CALLING = 1, CONNECTING = 2, TALKING = 3, OVER = 4;

    volatile String id;
    final String name, words;
    final boolean loud;         // I am looking for the phone: ring also if its sound is off
    volatile int state;
    volatile String end = "";   // why it is over
    volatile boolean muted, speaker;
    volatile boolean away;      // the line broke off, and the phone is trying to get it back
    volatile long since;

    Call(String id, String name, String words, boolean loud, int state) {
        this.id = id;
        this.name = name;
        this.words = words;
        this.loud = loud;
        this.state = state;
    }
}
