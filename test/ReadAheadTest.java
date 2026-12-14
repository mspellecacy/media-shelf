package local.mediashelf;

import java.io.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

/** Plain-JVM checks for ReadAhead against a local file with simulated SMB latency.
 *  Run from the top folder:
 *    javac -d /tmp/ra src/local/mediashelf/ReadAhead.java test/ReadAheadTest.java && java -cp /tmp/ra local.mediashelf.ReadAheadTest */
public class ReadAheadTest {
    static File file; static byte[] content; static int failures;

    /** A file source that costs latencyMs per request, like one SMB round trip. */
    static class Slow implements ReadAhead.Source {
        final RandomAccessFile f; final int latencyMs; final AtomicInteger requests; final long failAt;
        Slow(int latencyMs, AtomicInteger requests, long failAt) throws IOException {
            f = new RandomAccessFile(file, "r"); this.latencyMs = latencyMs; this.requests = requests; this.failAt = failAt;
        }
        public long length() throws IOException { return f.length(); }
        public int read(long off, byte[] b, int o, int n) throws IOException {
            requests.incrementAndGet();
            if (failAt >= 0 && off <= failAt && failAt < off + n) throw new IOException("injected failure");
            try { Thread.sleep(latencyMs); } catch (InterruptedException e) { throw new InterruptedIOException(); }
            f.seek(off); n = Math.min(n, 64 << 10);  // like jcifs, at most one 64 KB request per call
            return f.read(b, o, n);
        }
        public void close() throws IOException { f.close(); }
    }

    static ReadAhead cache(int latencyMs, AtomicInteger requests, long workerFailAt) {
        AtomicBoolean first = new AtomicBoolean(true);
        // The first opener call is the reader's own source; the rest are workers, which may fail.
        return new ReadAhead(() -> new Slow(latencyMs, requests, first.getAndSet(false) ? -1 : workerFailAt),
                2, 40, 48, m -> {});
    }

    static void check(boolean ok, String what) { if (!ok) { failures++; System.out.println("FAIL " + what); } }

    static void read(ReadAhead c, long off, int size, String what) throws IOException {
        byte[] b = new byte[size];
        int n = c.read(off, size, b);
        int expect = (int) Math.max(0, Math.min(size, content.length - off));
        check(n == expect, what + ": read " + n + " of " + expect + " at " + off);
        for (int i = 0; i < n; i++) if (b[i] != content[(int) off + i]) { check(false, what + ": byte mismatch at " + (off + i)); return; }
    }

    public static void main(String[] a) throws Exception {
        file = File.createTempFile("readahead", ".bin"); file.deleteOnExit();
        content = new byte[24 << 20 | 12345];  // 24 MB plus a ragged tail
        new Random(7).nextBytes(content);
        try (FileOutputStream o = new FileOutputStream(file)) { o.write(content); }

        // 1. Sequential 128 KB reads through the whole file.
        try (ReadAhead c = cache(5, new AtomicInteger(), -1)) {
            long t = System.nanoTime();
            for (long off = 0; off < content.length; off += 128 << 10) read(c, off, 128 << 10, "sequential");
            System.out.printf("sequential: %.2f s%n", (System.nanoTime() - t) / 1e9);
        }
        // 2. Random reads: correct, and no read-ahead traffic beyond what was asked.
        AtomicInteger requests = new AtomicInteger();
        try (ReadAhead c = cache(1, requests, -1)) {
            Random r = new Random(1);
            for (int i = 0; i < 200; i++) read(c, (long) (r.nextDouble() * content.length), 1 + r.nextInt(200 << 10), "random");
            Thread.sleep(300);
            check(requests.get() <= 200 * 5, "random reads made " + requests.get() + " requests (read-ahead should stay off)");
        }
        // 3. Idle then burst: after a sequential start and a pause, the burst comes from memory.
        try (ReadAhead c = cache(20, new AtomicInteger(), -1)) {
            long off = 0;
            for (int i = 0; i < 8; i++, off += 128 << 10) read(c, off, 128 << 10, "warm-up");
            Thread.sleep(2500);  // workers fill the window meanwhile
            long t = System.nanoTime();
            for (int i = 0; i < 40; i++, off += 128 << 10) read(c, off, 128 << 10, "burst");
            double ms = (System.nanoTime() - t) / 1e6;
            System.out.printf("burst of 5 MB after idle: %.0f ms (uncached would be ~%d ms)%n", ms, 40 * 2 * 20);
            check(ms < 200, "burst after idle took " + ms + " ms");
        }
        // 4. End of file: ragged last block, read past the end, read at the end.
        try (ReadAhead c = cache(1, new AtomicInteger(), -1)) {
            for (long off = content.length - (3 << 20); off < content.length; off += 100_000) read(c, off, 100_000, "tail");
            read(c, content.length - 10, 4096, "past end");
            read(c, content.length, 4096, "at end");
        }
        // 5. A worker fetch fails: the reader falls back to its own source and still gets the bytes.
        try (ReadAhead c = cache(2, new AtomicInteger(), 3L << 20)) {
            for (long off = 0; off < (8 << 20); off += 128 << 10) read(c, off, 128 << 10, "worker failure");
        }
        // 6. Close while a read waits on a slow fetch: the read ends (data or IOException), workers exit.
        ReadAhead c = cache(400, new AtomicInteger(), -1);
        read(c, 0, 128 << 10, "slow start"); read(c, 128 << 10, 128 << 10, "slow next");
        ExecutorService ex = Executors.newSingleThreadExecutor();
        Future<?> pending = ex.submit(() -> { try { read(c, 256 << 10, 512 << 10, "during close"); } catch (IOException ignored) {} return null; });
        Thread.sleep(100);
        long t = System.nanoTime(); c.close();
        check((System.nanoTime() - t) / 1e6 < 50, "close blocked");
        pending.get(5, TimeUnit.SECONDS);
        ex.shutdown();
        Thread.sleep(1500);
        long alive = Thread.getAllStackTraces().keySet().stream().filter(th -> th.getName().startsWith("Read-ahead")).count();
        check(alive == 0, alive + " read-ahead threads still running after close");

        System.out.println(failures == 0 ? "ALL PASSED" : failures + " FAILED");
        System.exit(failures == 0 ? 0 : 1);
    }
}
