package local.mediashelf;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.view.*;
import android.widget.*;
import java.util.*;

/** Which app plays a video: the built-in Player or another installed player. "Always" is kept here,
 *  once for every file type, instead of in Android's per-type defaults (mkv, mp4 and avi apart). */
final class Players {
    static final String BUILT_IN = "builtin";

    static SharedPreferences prefs(Context c) { return c.getSharedPreferences("players", Context.MODE_PRIVATE); }

    static Intent view(Uri uri) {
        return new Intent(Intent.ACTION_VIEW).setDataAndType(uri, Library.mime(Streams.path(uri)))
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
    }

    /** Installed players for this file, as the system chooser lists them. */
    static List<ResolveInfo> apps(Context c, Intent view) {
        PackageManager pm = c.getPackageManager();
        List<ResolveInfo> found = new ArrayList<>(pm.queryIntentActivities(view, PackageManager.MATCH_DEFAULT_ONLY));
        found.removeIf(r -> r.activityInfo.packageName.equals(c.getPackageName()));
        // Like the system chooser, drop fallbacks ranked below the real players (Android TV's "no app" stub).
        int top = Integer.MIN_VALUE;
        for (ResolveInfo r : found) top = Math.max(top, r.priority);
        final int best = top;
        found.removeIf(r -> r.priority < best);
        Collections.sort(found, new ResolveInfo.DisplayNameComparator(pm));
        return found;
    }

    static String id(ResolveInfo r) {
        return new ComponentName(r.activityInfo.packageName, r.activityInfo.name).flattenToString();
    }

    /** OK on a video: the remembered player, or the picker if none is remembered or it can't open this type. */
    static void play(Activity a, Uri uri) {
        String saved = prefs(a).getString("player", null);
        if (BUILT_IN.equals(saved)) { launch(a, uri, saved, false); return; }
        if (saved != null) for (ResolveInfo r : apps(a, view(uri)))
            if (id(r).equals(saved)) { launch(a, uri, saved, false); return; }
        choose(a, uri, true, null);
    }

    /** Pick a player, then "Just once" or "Always". after runs when the picker closes. */
    static void choose(Activity a, Uri uri, boolean builtIn, Runnable after) {
        PackageManager pm = a.getPackageManager();
        List<String> ids = new ArrayList<>();
        List<CharSequence> names = new ArrayList<>();
        List<Drawable> icons = new ArrayList<>();
        if (builtIn) { ids.add(BUILT_IN); names.add("Media Shelf (built-in)"); icons.add(a.getApplicationInfo().loadIcon(pm)); }
        for (ResolveInfo r : apps(a, view(uri))) { ids.add(id(r)); names.add(r.loadLabel(pm)); icons.add(r.loadIcon(pm)); }
        if (ids.isEmpty()) {
            Toast.makeText(a, "No other video player is installed", Toast.LENGTH_LONG).show();
            if (after != null) after.run();
            return;
        }
        int size = Math.round(a.getResources().getDisplayMetrics().density * 36);
        ListAdapter rows = new BaseAdapter() {
            public int getCount() { return ids.size(); }
            public Object getItem(int i) { return ids.get(i); }
            public long getItemId(int i) { return i; }
            public View getView(int i, View v, ViewGroup parent) {
                TextView t = (TextView) (v != null ? v : LayoutInflater.from(parent.getContext())
                        .inflate(android.R.layout.select_dialog_singlechoice, parent, false));
                Drawable icon = icons.get(i);
                icon.setBounds(0, 0, size, size);
                t.setText(names.get(i));
                t.setCompoundDrawablesRelative(icon, null, null, null);
                t.setCompoundDrawablePadding(size / 2);
                return t;
            }
        };
        new AlertDialog.Builder(a).setTitle("Play with")
            .setSingleChoiceItems(rows, Math.max(0, ids.indexOf(prefs(a).getString("player", null))), (d, w) -> {})
            .setNegativeButton("Just once", (d, w) -> launch(a, uri, ids.get(checked(d)), false))
            .setPositiveButton("Always", (d, w) -> launch(a, uri, ids.get(checked(d)), true))
            .setOnDismissListener(d -> { if (after != null) after.run(); })
            .show();
    }

    static int checked(DialogInterface d) { return Math.max(0, ((AlertDialog) d).getListView().getCheckedItemPosition()); }

    static void launch(Activity a, Uri uri, String id, boolean always) {
        if (always) prefs(a).edit().putString("player", id).apply();
        try {
            a.startActivity(BUILT_IN.equals(id) ? new Intent(a, Player.class).setData(uri)
                    : view(uri).setComponent(ComponentName.unflattenFromString(id)));
        } catch (ActivityNotFoundException | SecurityException e) {
            Toast.makeText(a, "Couldn’t open that player", Toast.LENGTH_LONG).show();
        }
    }
}
