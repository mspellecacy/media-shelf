import java.io.*;
import java.nio.file.*;
import java.util.*;
import jcifs.CIFSContext;
import jcifs.config.PropertyConfiguration;
import jcifs.context.BaseContext;
import jcifs.smb.SmbFile;

/**
 * Uploads a staging tree to smb://HOST/SHARE as GUEST, the identity the app writes with, so files
 * and folders stay writable by the app. A staged file named X.__delete__ deletes X (file or folder).
 * Usage: java -cp '.build/lib/*:.build/tools' ShareSync STAGE_DIR HOST SHARE
 */
public class ShareSync {
    public static void main(String[] a) throws Exception {
        Path stage = Paths.get(a[0]);
        String root = "smb://" + a[1] + "/" + a[2] + "/";
        Properties p = new Properties();
        p.setProperty("jcifs.smb.client.minVersion", "SMB202"); p.setProperty("jcifs.smb.client.maxVersion", "SMB311");
        p.setProperty("jcifs.resolveOrder", "DNS"); p.setProperty("jcifs.smb.client.dfs.disabled", "true");
        CIFSContext guest = new BaseContext(new PropertyConfiguration(p)).withGuestCrendentials();
        Set<String> made = new HashSet<>();
        int sent = 0, failed = 0;
        List<Path> files = new ArrayList<>();
        try (java.util.stream.Stream<Path> s = Files.walk(stage)) { s.filter(Files::isRegularFile).sorted().forEach(files::add); }
        for (Path f : files) {
            String rel = stage.relativize(f).toString().replace(File.separatorChar, '/');
            boolean delete = rel.endsWith(".__delete__");
            if (delete) rel = rel.substring(0, rel.length() - 11);
            String url = root + rel;
            try {
                if (delete) {
                    try (SmbFile t = new SmbFile(url, guest)) {
                        if (t.exists()) { if (t.isDirectory()) try (SmbFile d = new SmbFile(url + "/", guest)) { d.delete(); } else t.delete(); }
                    }
                } else {
                    String parent = url.substring(0, url.lastIndexOf('/') + 1);
                    if (made.add(parent)) try (SmbFile d = new SmbFile(parent, guest)) { if (!d.exists()) d.mkdirs(); }
                    try (SmbFile t = new SmbFile(url, guest); OutputStream out = t.getOutputStream()) { Files.copy(f, out); }
                }
                Files.delete(f);
                sent++;
            } catch (Exception e) { failed++; System.err.println("failed " + rel + ": " + e.getMessage()); }
        }
        System.out.println("synced " + sent + ", failed " + failed);
        if (failed > 0) System.exit(1);
    }
}
