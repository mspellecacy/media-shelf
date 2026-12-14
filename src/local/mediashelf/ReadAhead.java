package local.mediashelf;

import java.io.*;
import java.util.*;
import java.util.function.Consumer;

/** Serves a player's reads of one file, fetching ahead in blocks on background workers once the
 *  reads run sequentially, so a player that stops reading and then asks for a burst gets it from
 *  memory. Reads that jump about (probing, seeking) go straight to the source, as before.
 *  It also logs request timing: a per-second summary, and a line for each slow request or long
 *  pause, so logcat shows whether a stall is the player waiting on us or the player pausing. */
final class ReadAhead implements Closeable {
    interface Source extends Closeable {
        long length() throws IOException;
        /** Reads up to len bytes at offset; returns the count read, or -1 at end of file. */
        int read(long offset, byte[] b, int off, int len) throws IOException;
    }
    interface Opener { Source open() throws IOException; }

    static final int BLOCK = 256 << 10;
    final int maxAhead, maxBlocks;
    private final Opener opener;
    private final Consumer<String> log;

    // Reader side: used only by the thread that calls length(), read() and close().
    private Source direct;
    private long length = -1, lastReturn, lastSummary, lastEnd = -1;
    private int sReads, sHits, sWaits, sDirect; private long sBytes, sSvc, sSvcMax, sGapMax;
    private long totalReads, totalBytes, totalHitBytes;

    // Shared with the workers, guarded by this.
    private final TreeMap<Long, byte[]> blocks = new TreeMap<>();
    private final Set<Long> loading = new HashSet<>();
    private final ArrayDeque<byte[]> spare = new ArrayDeque<>();
    private long cursor, retryAt, fetched, fetchNanos;
    private int ahead;
    private boolean closed;

    ReadAhead(Opener opener, int workers, int maxAhead, int maxBlocks, Consumer<String> log) {
        this.opener = opener; this.maxAhead = maxAhead; this.maxBlocks = Math.max(maxBlocks, maxAhead + 8); this.log = log;
        for (int i = 0; i < workers; i++) {
            Thread t = new Thread(this::work, "Read-ahead " + (i + 1));
            t.setDaemon(true); t.start();
        }
    }

    private Source direct() throws IOException {
        if (direct == null) direct = opener.open();
        return direct;
    }

    long length() throws IOException {
        if (length < 0) { length = direct().length(); synchronized (this) { notifyAll(); } }
        return length;
    }

    private int blockLength(long b) { return (int) Math.min(BLOCK, length - b * BLOCK); }

    /** Fills data with min(size, bytes left) bytes from offset: never a short read before end of file. */
    int read(long offset, int size, byte[] data) throws IOException {
        long start = System.nanoTime();
        long gap = lastReturn == 0 ? 0 : (start - lastReturn) / 1_000_000;
        long len = length();
        if (offset < 0 || offset >= len || size <= 0) return 0;
        int want = (int) Math.min(size, len - offset);
        synchronized (this) {
            if (closed) throw new IOException("closed");
            boolean sequential = lastEnd >= 0 && Math.abs(offset - lastEnd) <= 2L * BLOCK;
            ahead = sequential ? Math.min(maxAhead, Math.max(8, ahead * 2)) : 0;
            cursor = (offset + want) / BLOCK;  // workers fetch from where this read ends
            notifyAll();
        }
        int done = 0; boolean waited = false, wentDirect = false;
        while (done < want) {
            long pos = offset + done, b = pos / BLOCK;
            int in = (int) (pos - b * BLOCK), n = Math.min(want - done, blockLength(b) - in);
            boolean copied = false;
            synchronized (this) {
                long deadline = System.nanoTime() + 3_000_000_000L;  // past this, read it ourselves
                while (!closed && !blocks.containsKey(b) && loading.contains(b)) {
                    long left = deadline - System.nanoTime();
                    if (left <= 0) break;
                    waited = true;
                    try { wait(Math.max(1, left / 1_000_000)); } catch (InterruptedException e) { throw new InterruptedIOException(); }
                }
                if (closed) throw new IOException("closed");
                byte[] buf = blocks.get(b);
                if (buf != null) { System.arraycopy(buf, in, data, done, n); copied = true; }
            }
            if (!copied) { readFully(direct(), pos, data, done, n); wentDirect = true; }
            else totalHitBytes += n;
            done += n;
        }
        synchronized (this) { lastEnd = offset + done; cursor = lastEnd / BLOCK; notifyAll(); }
        long end = System.nanoTime(), svc = (end - start) / 1_000_000;
        lastReturn = end;
        sReads++; sBytes += done; sSvc += svc; sSvcMax = Math.max(sSvcMax, svc); sGapMax = Math.max(sGapMax, gap);
        if (waited) sWaits++; else if (wentDirect) sDirect++; else sHits++;
        totalReads++; totalBytes += done;
        if (svc >= 50 || gap >= 1000)
            log.accept(String.format(Locale.US, "read @%d +%d: %d ms%s, after %d ms idle", offset, size, svc,
                    waited ? " (waited for read-ahead)" : wentDirect ? " (direct)" : " (memory)", gap));
        if (end - lastSummary >= 1_000_000_000L) summary(end);
        return done;
    }

    private void summary(long now) {
        double secs = lastSummary == 0 ? 1 : (now - lastSummary) / 1e9;
        long f, fn; int cached, a;
        synchronized (this) { f = fetched; fn = fetchNanos; fetched = 0; fetchNanos = 0; cached = blocks.size(); a = ahead; }
        log.accept(String.format(Locale.US,
                "%.1fs: %d reads %d KB (%.1f Mb/s), service avg %d max %d ms, longest idle %d ms; memory %d waited %d direct %d; fetched %d blocks avg %d ms; %d MB held, %d blocks ahead",
                secs, sReads, sBytes >> 10, sBytes * 8 / secs / 1e6, sReads == 0 ? 0 : sSvc / sReads, sSvcMax, sGapMax,
                sHits, sWaits, sDirect, f, f == 0 ? 0 : fn / f / 1_000_000, (long) cached * BLOCK >> 20, a));
        lastSummary = now; sReads = sHits = sWaits = sDirect = 0; sBytes = sSvc = sSvcMax = sGapMax = 0;
    }

    static void readFully(Source s, long pos, byte[] b, int off, int n) throws IOException {
        while (n > 0) {
            int r = s.read(pos, b, off, n);
            if (r <= 0) throw new EOFException("short read at " + pos);
            pos += r; off += r; n -= r;
        }
    }

    /** First block in the window ahead of the player that is neither held nor being fetched. */
    private long pick() {
        if (length < 0 || ahead == 0 || System.nanoTime() < retryAt) return -1;
        long last = Math.min(cursor + ahead, (length - 1) / BLOCK);
        for (long b = cursor; b <= last; b++) if (!blocks.containsKey(b) && !loading.contains(b)) return b;
        return -1;
    }

    /** Over the cap, drop blocks behind the player first (lowest first), then the furthest ahead. */
    private void evict() {
        while (blocks.size() > maxBlocks) {
            long first = blocks.firstKey();
            byte[] gone = blocks.remove(first < cursor ? first : blocks.lastKey());
            if (spare.size() < 4) spare.push(gone);
        }
    }

    private void work() {
        Source src = null;
        try {
            while (true) {
                long b = -1; byte[] buf;
                synchronized (this) {
                    while (!closed && (b = pick()) < 0) wait(250);
                    if (closed) return;
                    loading.add(b);
                    buf = spare.isEmpty() ? new byte[BLOCK] : spare.pop();
                }
                long t = System.nanoTime(); boolean ok = false;
                try {
                    if (src == null) src = opener.open();
                    readFully(src, b * BLOCK, buf, 0, blockLength(b));
                    ok = true;
                } catch (IOException e) {
                    log.accept("read-ahead fetch at block " + b + " failed: " + e);
                    closeQuietly(src); src = null;
                }
                synchronized (this) {
                    loading.remove(b);
                    if (ok && !closed) { blocks.put(b, buf); fetched++; fetchNanos += System.nanoTime() - t; evict(); }
                    else { if (spare.size() < 4) spare.push(buf); if (!ok) retryAt = System.nanoTime() + 1_000_000_000L; }
                    notifyAll();
                }
            }
        } catch (InterruptedException ignored) {
        } finally { closeQuietly(src); }
    }

    /** Doesn't wait for workers: one stuck in a slow read exits when that read returns. */
    public void close() {
        synchronized (this) {
            if (closed) return;
            closed = true; blocks.clear(); spare.clear(); notifyAll();
        }
        closeQuietly(direct);
        log.accept(String.format(Locale.US, "closed after %d reads, %d MB, %d%% from memory",
                totalReads, totalBytes >> 20, totalBytes == 0 ? 0 : totalHitBytes * 100 / totalBytes));
    }

    static void closeQuietly(Closeable c) { try { if (c != null) c.close(); } catch (IOException ignored) {} }
}
