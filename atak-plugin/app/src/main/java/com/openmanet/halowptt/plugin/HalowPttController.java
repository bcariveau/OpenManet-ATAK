package com.openmanet.halowptt.plugin;

import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.preference.PreferenceManager;

import com.atakmap.android.maps.MapView;
import com.openmanet.halowptt.map.SpeakerHighlighter;
import com.openmanet.halowptt.net.NodeLink;

import org.json.JSONObject;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Owns the node link and the speaker rings for the life of the plugin. It runs whether or
 * not the drop-down is open, so the speaker-mic and map callouts always work.
 */
public final class HalowPttController implements NodeLink.Listener {
    public static final String PREF_HOST = "halowptt_node_host";
    public static final String PREF_TOKEN = "halowptt_token";

    /** UI callbacks, always delivered on the main thread. */
    public interface Ui {
        void onConnection(boolean connected, String nodeIp);
        void onStatus(JSONObject status);
        void onTalkers(Map<Long, JSONObject> speaking);
    }

    private final MapView mapView;
    private final SharedPreferences prefs;
    private final NodeLink link;
    private final SpeakerHighlighter highlighter;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<Long, JSONObject> speaking = new LinkedHashMap<>();
    private Ui ui;
    private JSONObject lastStatus;
    private boolean connected;
    private String nodeIp;

    public HalowPttController(MapView mapView) {
        this.mapView = mapView;
        this.prefs = PreferenceManager.getDefaultSharedPreferences(mapView.getContext());
        this.link = new NodeLink(mapView.getContext(), this);
        this.highlighter = new SpeakerHighlighter(mapView);
    }

    public void start() {
        link.start(prefs.getString(PREF_HOST, ""), prefs.getString(PREF_TOKEN, ""),
                MapView.getDeviceUid(), mapView.getDeviceCallsign());
    }

    public void applySettings(String host, String token) {
        prefs.edit().putString(PREF_HOST, host).putString(PREF_TOKEN, token).apply();
        start();
    }

    public String host() { return prefs.getString(PREF_HOST, ""); }
    public String token() { return prefs.getString(PREF_TOKEN, ""); }

    public void dispose() {
        link.stop();
        highlighter.dispose();
        ui = null;
    }

    public void setUi(Ui ui) {
        this.ui = ui;
        if (ui != null) { // replay current state into a freshly opened panel
            ui.onConnection(connected, nodeIp);
            if (lastStatus != null) ui.onStatus(lastStatus);
            ui.onTalkers(new LinkedHashMap<>(speaking));
        }
    }

    // ---- commands from the UI ----------------------------------------------------

    public void ptt(boolean keyed) { link.setPtt(keyed); }
    public void talkgroupNext() { link.talkgroup("next", 0); }
    public void talkgroupPrev() { link.talkgroup("prev", 0); }
    public void volume(int pct) { link.setVolume(pct); }

    // ---- NodeLink.Listener (background thread) ------------------------------------

    @Override
    public void onConnection(final boolean c, final String ip) {
        main.post(() -> {
            connected = c;
            nodeIp = ip;
            if (!c) clearTalkers();
            if (ui != null) ui.onConnection(c, ip);
        });
    }

    @Override
    public void onStatus(final JSONObject s) {
        main.post(() -> {
            lastStatus = s;
            // the callsign can change in ATAK settings, so keep the node's copy current
            link.updateIdentity(MapView.getDeviceUid(), mapView.getDeviceCallsign());
            if (ui != null) ui.onStatus(s);
        });
    }

    @Override
    public void onTalker(final JSONObject t) {
        main.post(() -> {
            long ssrc = t.optLong("ssrc");
            boolean on = t.optBoolean("speaking");
            String uid = t.isNull("uid") ? null : t.optString("uid", null);
            if (on) speaking.put(ssrc, t); else speaking.remove(ssrc);
            highlighter.setSpeaking(uid, on);
            if (ui != null) ui.onTalkers(new LinkedHashMap<>(speaking));
        });
    }

    private void clearTalkers() {
        for (JSONObject t : speaking.values()) {
            highlighter.setSpeaking(t.isNull("uid") ? null : t.optString("uid", null), false);
        }
        speaking.clear();
        if (ui != null) ui.onTalkers(new LinkedHashMap<>(speaking));
    }
}
