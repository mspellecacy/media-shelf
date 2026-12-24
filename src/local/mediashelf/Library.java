package local.mediashelf;

import android.net.Uri;
import java.io.*;
import java.net.InetAddress;
import java.util.concurrent.ConcurrentHashMap;
import java.util.*;
import jcifs.CIFSContext;
import jcifs.config.PropertyConfiguration;
import jcifs.context.BaseContext;
import jcifs.smb.SmbFile;

final class Library {
    private static CIFSContext guest;
    private static volatile String host;
    private static final Set<String> made = ConcurrentHashMap.newKeySet();

    // Android TV can't resolve mDNS .local names, so each lookup used to stall
    // before falling back to share.conf's address. Resolve once per process.
    static String host() {
        String h = host;
        if (h != null) return h;
        h = Nas.ADDRESS.isEmpty() ? Nas.HOST : Nas.ADDRESS;
        try { for (InetAddress a : InetAddress.getAllByName(Nas.HOST))
            if (a instanceof java.net.Inet4Address) { h = a.getHostAddress(); break; }
        } catch (Exception ignored) {}
        return host = h;
    }

    /** Previews and metadata for entries of dir live in a mirror tree under the library root
     *  (movies/.mediashelf/...), so writing them never changes a media folder's modified time. */
    static String cacheDir(String dir) {
        int s = dir.indexOf('/');
        return s < 0 ? dir + "/.mediashelf" : dir.substring(0, s) + "/.mediashelf" + dir.substring(s);
    }

    static byte[] read(String path) throws Exception {
        try (SmbFile f = open(path, false); InputStream in = f.getInputStream()) { return readAll(in); }
    }

    static void write(String path, byte[] data) throws Exception {
        String parent = path.substring(0, path.lastIndexOf('/'));
        if (made.add(parent)) {
            try (SmbFile d = open(parent, true)) { if (!d.exists()) d.mkdirs(); }
            catch (Exception e) { made.remove(parent); throw e; }
        }
        try (SmbFile f = open(path, false); OutputStream out = f.getOutputStream()) { out.write(data); }
    }

    static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[32768];
        for (int n; (n = in.read(buf)) > 0; ) b.write(buf, 0, n);
        return b.toByteArray();
    }
    static synchronized CIFSContext guest() throws Exception {
        if (guest == null) {
            Properties p = new Properties();
            p.setProperty("jcifs.smb.client.minVersion", "SMB202");
            p.setProperty("jcifs.smb.client.maxVersion", "SMB311");
            p.setProperty("jcifs.smb.client.connTimeout", "5000");
            p.setProperty("jcifs.smb.client.responseTimeout", "12000");
            // The share is plain Samba addressed by IP: skip NetBIOS lookups and DFS referrals per request.
            p.setProperty("jcifs.resolveOrder", "DNS");
            p.setProperty("jcifs.smb.client.dfs.disabled", "true");
            guest = new BaseContext(new PropertyConfiguration(p)).withGuestCrendentials();
        }
        return guest;
    }

    static SmbFile snapshotFile(String name) throws Exception {
        if (!name.matches("[a-z0-9.-]+") || name.startsWith(".")) throw new IllegalArgumentException();
        return new SmbFile(new java.net.URL(null, "smb://" + host() + "/" + Nas.SHARE +
            "/.mediashelf/snapshots/" + name, guest().getUrlHandler()), guest());
    }

    static SmbFile open(String path, boolean directory) throws Exception {
        String[] parts = path.split("/", -1);
        if (!(parts[0].equals("movies") || parts[0].equals("tv"))) throw new IllegalArgumentException();
        for (String s : parts)
            if (s.isEmpty() || s.equals(".") || s.equals("..") || s.contains("\\") || s.contains("\u0000"))
                throw new IllegalArgumentException();
        // jcifs takes the actual SMB name, not a percent-escaped HTTP path.
        return new SmbFile(new java.net.URL(null, "smb://" + host() + "/" + Nas.SHARE + "/" + path +
            (directory ? "/" : ""), guest().getUrlHandler()), guest());
    }

    static boolean video(String name) {
        return name.toLowerCase(Locale.ROOT).matches(".*\\.(mkv|mp4|m4v|avi|mov|wmv|ts|m2ts|mts|webm|mpg|mpeg|vob|flv|3gp|ogm|ogv)");
    }
    static Uri uri(String path) {
        return new Uri.Builder().scheme("content").authority("local.mediashelf.stream").appendPath(path).build();
    }
    static String mime(String path) {
        String extension = path.substring(path.lastIndexOf('.')+1).toLowerCase(Locale.ROOT);
        String type = android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension);
        return type == null ? "video/*" : type;
    }
}
