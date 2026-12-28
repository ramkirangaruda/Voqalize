package in.highwaysaathi.app;

import android.app.SearchManager;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.AudioManager;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.view.KeyEvent;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Music for the road, played by the driver's own music app (the server picks what: app/music.py).
 *
 * <ul>
 *   <li>{@code play}: Android's "play from search" ({@link MediaStore#INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH}),
 *       the same request a voice assistant sends. YouTube Music and Spotify start playing the search
 *       without the driver touching anything. If that app does not take it, the search link opens
 *       instead. Then Saathi's own screen is brought back to the front, so the map stays in view.</li>
 *   <li>{@code key}: pause, play and next song as media keys, to whatever is playing.</li>
 *   <li>{@code apps}: which of the music apps this phone has (the manifest's {@code <queries>}
 *       lists them; Android 11+ hides other apps' presence without it).</li>
 * </ul>
 * Nothing here needs a permission or an account.
 */
@CapacitorPlugin(name = "SaathiMusic")
public class SaathiMusicPlugin extends Plugin {

    private static final String[][] APPS = {
        { "youtube_music", "com.google.android.apps.youtube.music" },
        { "spotify", "com.spotify.music" },
        { "jiosaavn", "com.jio.media.jiobeats" },
        { "youtube", "com.google.android.youtube" },
    };

    private boolean installed(String pkg) {
        if (pkg == null || pkg.isEmpty()) return false;
        try {
            getContext().getPackageManager().getPackageInfo(pkg, 0);
            return true;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }

    @PluginMethod
    public void apps(PluginCall call) {
        JSArray list = new JSArray();
        for (String[] a : APPS) if (installed(a[1])) list.put(a[0]);
        JSObject o = new JSObject();
        o.put("apps", list);
        call.resolve(o);
    }

    @PluginMethod
    public void play(PluginCall call) {
        String query = call.getString("query", "");
        String pkg = call.getString("package", "");
        String url = call.getString("url", "");
        int returnMs = call.getInt("returnAfterMs", 2500);
        JSObject o = new JSObject();
        String via = null;
        if (!query.isEmpty()) {
            Intent i = new Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH);
            i.putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*");
            i.putExtra(SearchManager.QUERY, query);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (installed(pkg)) i.setPackage(pkg);
            try {
                getContext().startActivity(i);
                via = "play_from_search";
            } catch (ActivityNotFoundException | SecurityException e) {
                via = null;
            }
        }
        if (via == null && !url.isEmpty()) {
            Intent v = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
            v.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (installed(pkg)) v.setPackage(pkg);
            try {
                getContext().startActivity(v);
                via = "link";
            } catch (ActivityNotFoundException | SecurityException e) {
                try {
                    v.setPackage(null);
                    getContext().startActivity(v);
                    via = "link";
                } catch (ActivityNotFoundException | SecurityException e2) {
                    via = null;
                }
            }
        }
        if (via != null && returnMs > 0) {
            // Back to the map: the music keeps playing in the background.
            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                try {
                    Intent back = new Intent(getContext(), MainActivity.class);
                    back.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
                    getContext().startActivity(back);
                } catch (Exception ignored) {
                    // Android may refuse to bring an app forward from the background; the driver taps back.
                }
            }, returnMs);
        }
        o.put("ok", via != null);
        o.put("via", via == null ? "none" : via);
        call.resolve(o);
    }

    @PluginMethod
    public void key(PluginCall call) {
        String op = call.getString("op", "");
        int code;
        switch (op) {
            case "pause": code = KeyEvent.KEYCODE_MEDIA_PAUSE; break;
            case "resume": code = KeyEvent.KEYCODE_MEDIA_PLAY; break;
            case "next_song": code = KeyEvent.KEYCODE_MEDIA_NEXT; break;
            default:
                call.reject("unknown op " + op);
                return;
        }
        AudioManager am = (AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE);
        am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, code));
        am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, code));
        JSObject o = new JSObject();
        o.put("ok", true);
        call.resolve(o);
    }
}
