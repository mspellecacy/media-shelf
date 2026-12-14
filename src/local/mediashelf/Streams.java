package local.mediashelf;

import android.content.*;
import android.database.*;
import android.net.Uri;
import android.os.*;
import android.os.storage.StorageManager;
import android.provider.OpenableColumns;
import android.system.*;
import android.util.Log;
import java.io.*;
import jcifs.smb.SmbFile;
import jcifs.smb.SmbRandomAccessFile;

public class Streams extends ContentProvider {
    public boolean onCreate() { return true; }
    static String path(Uri uri) {
        String p = uri.getLastPathSegment();
        if (p == null || !(p.startsWith("movies/") || p.startsWith("tv/")) || !Library.video(p))
            throw new IllegalArgumentException("Invalid media path");
        return p;
    }
    public String getType(Uri uri) { return Library.mime(path(uri)); }
    public Cursor query(Uri uri, String[] projection, String selection, String[] args, String sort) {
        String p = path(uri);
        if (projection == null) projection = new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE};
        MatrixCursor c = new MatrixCursor(projection);
        Object[] values = new Object[projection.length];
        for (int i=0; i<values.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(projection[i])) values[i]=p.substring(p.lastIndexOf('/')+1);
            if (OpenableColumns.SIZE.equals(projection[i])) values[i]=uri.getQueryParameter("size");
        }
        c.addRow(values);
        return c;
    }
    /** One open file on the share, read the way the playback stream reads it. */
    static final class SmbSource implements ReadAhead.Source {
        final SmbFile file;
        final SmbRandomAccessFile stream;
        SmbSource(String path) throws IOException {
            try { file = Library.open(path, false); } catch (IOException e) { throw e; } catch (Exception e) { throw new IOException(e); }
            try { stream = new SmbRandomAccessFile(file, "r"); } catch (IOException e) { file.close(); throw e; }
        }
        public long length() throws IOException { return stream.length(); }
        public int read(long offset, byte[] b, int off, int len) throws IOException { stream.seek(offset); return stream.read(b, off, len); }
        public void close() throws IOException { try { stream.close(); } finally { file.close(); } }
    }

    // Read-ahead: two workers keep up to 40 MB fetched past the player (about a minute of a
    // typical 4K encode, several seconds of a remux), holding at most 48 MB per open stream.
    static final int WORKERS = 2, AHEAD_BLOCKS = 160, MAX_BLOCKS = 192;

    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException("Read only");
        String p = path(uri);
        String name = p.substring(p.lastIndexOf('/') + 1);
        HandlerThread worker = new HandlerThread("SMB playback");
        worker.start();
        ReadAhead cache = new ReadAhead(() -> new SmbSource(p), WORKERS, AHEAD_BLOCKS, MAX_BLOCKS,
                m -> Log.i("MediaShelf", name + ": " + m));
        Log.i("MediaShelf", name + ": opened for " + getCallingPackage());
        try {
            return getContext().getSystemService(StorageManager.class).openProxyFileDescriptor(
                ParcelFileDescriptor.MODE_READ_ONLY, new ProxyFileDescriptorCallback() {
                    public long onGetSize() throws ErrnoException {
                        try { return cache.length(); } catch (IOException e) { throw new ErrnoException("size", OsConstants.EIO, e); }
                    }
                    public int onRead(long offset, int size, byte[] data) throws ErrnoException {
                        try { return cache.read(offset, size, data); }
                        catch (IOException e) { Log.w("MediaShelf", name + ": read failed at " + offset, e); throw new ErrnoException("read", OsConstants.EIO, e); }
                    }
                    public void onRelease() { cache.close(); worker.quitSafely(); }
                }, new Handler(worker.getLooper()));
        } catch (IOException e) { cache.close(); worker.quitSafely(); throw new FileNotFoundException(e.getMessage()); }
    }
    public Uri insert(Uri u, ContentValues v) { throw new UnsupportedOperationException(); }
    public int update(Uri u, ContentValues v,String s,String[] a) { throw new UnsupportedOperationException(); }
    public int delete(Uri u,String s,String[] a) { throw new UnsupportedOperationException(); }
}
