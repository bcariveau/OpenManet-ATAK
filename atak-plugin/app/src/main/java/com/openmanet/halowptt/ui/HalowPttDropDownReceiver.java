package com.openmanet.halowptt.ui;

import android.annotation.SuppressLint;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.view.MotionEvent;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.SeekBar;
import android.widget.TextView;

import com.atak.plugins.impl.PluginLayoutInflater;
import com.atakmap.android.dropdown.DropDown;
import com.atakmap.android.dropdown.DropDownReceiver;
import com.atakmap.android.maps.MapView;
import com.openmanet.halowptt.R;
import com.openmanet.halowptt.plugin.HalowPttController;

import org.json.JSONObject;

import java.util.Locale;
import java.util.Map;

public class HalowPttDropDownReceiver extends DropDownReceiver
        implements DropDown.OnStateListener, HalowPttController.Ui {

    public static final String SHOW = "com.openmanet.halowptt.SHOW_PANEL";
    private static final int TX_RED = Color.rgb(211, 47, 47);

    private final Context pluginContext;
    private final HalowPttController controller;
    private final View root;
    private final TextView conn, tg, talkers, linkView, volumeLabel;
    private final Button ptt;
    private final EditText host, token;
    private boolean volumeTouched;

    @SuppressLint("ClickableViewAccessibility")
    public HalowPttDropDownReceiver(MapView mapView, Context pluginContext, HalowPttController controller) {
        super(mapView);
        this.pluginContext = pluginContext;
        this.controller = controller;
        root = PluginLayoutInflater.inflate(pluginContext, R.layout.halowptt_panel, null);
        conn = root.findViewById(R.id.hp_conn);
        tg = root.findViewById(R.id.hp_tg);
        talkers = root.findViewById(R.id.hp_talkers);
        linkView = root.findViewById(R.id.hp_link);
        volumeLabel = root.findViewById(R.id.hp_volume_label);
        ptt = root.findViewById(R.id.hp_ptt);
        host = root.findViewById(R.id.hp_host);
        token = root.findViewById(R.id.hp_token);

        ptt.setOnTouchListener((v, ev) -> {
            switch (ev.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    controller.ptt(true);
                    v.setPressed(true);
                    return true;
                case MotionEvent.ACTION_UP:
                case MotionEvent.ACTION_CANCEL:
                    controller.ptt(false);
                    v.setPressed(false);
                    return true;
            }
            return false;
        });
        root.findViewById(R.id.hp_tg_next).setOnClickListener(v -> controller.talkgroupNext());
        root.findViewById(R.id.hp_tg_prev).setOnClickListener(v -> controller.talkgroupPrev());
        ((SeekBar) root.findViewById(R.id.hp_volume)).setOnSeekBarChangeListener(
                new SeekBar.OnSeekBarChangeListener() {
                    @Override public void onProgressChanged(SeekBar s, int p, boolean fromUser) {
                        if (fromUser) volumeLabel.setText("Speaker volume " + p + "%");
                    }
                    @Override public void onStartTrackingTouch(SeekBar s) { volumeTouched = true; }
                    @Override public void onStopTrackingTouch(SeekBar s) {
                        controller.volume(s.getProgress());
                        volumeTouched = false;
                    }
                });
        root.findViewById(R.id.hp_apply).setOnClickListener(v ->
                controller.applySettings(host.getText().toString().trim(), token.getText().toString()));
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (SHOW.equals(intent.getAction())) {
            host.setText(controller.host());
            token.setText(controller.token());
            showDropDown(root, HALF_WIDTH, FULL_HEIGHT, FULL_WIDTH, HALF_HEIGHT, false, this);
        }
    }

    @Override
    public void disposeImpl() {
        controller.setUi(null);
    }

    // ---- DropDown.OnStateListener ----------------------------------------------------

    @Override public void onDropDownVisible(boolean visible) {
        controller.setUi(visible ? this : null);
        if (!visible) controller.ptt(false); // never leave the mic keyed behind a hidden panel
    }
    @Override public void onDropDownSelectionRemoved() { }
    @Override public void onDropDownSizeChanged(double width, double height) { }
    @Override public void onDropDownClose() {
        controller.ptt(false);
        controller.setUi(null);
    }

    // ---- HalowPttController.Ui (main thread) -----------------------------------------

    @Override
    public void onConnection(boolean connected, String nodeIp) {
        conn.setText(connected ? "● Node " + nodeIp : pluginContext.getString(R.string.hp_searching));
        conn.setTextColor(connected ? Color.rgb(102, 187, 106) : Color.rgb(255, 167, 38));
        ptt.setEnabled(connected);
    }

    @Override
    public void onStatus(JSONObject s) {
        tg.setText("TG " + s.optInt("tg"));
        boolean tx = s.optBoolean("tx");
        boolean tot = s.optBoolean("tot");
        ptt.setText(tot ? R.string.hp_ptt_tot : tx ? R.string.hp_ptt_tx : R.string.hp_ptt_idle);
        ptt.setBackgroundColor(tx || tot ? TX_RED : Color.DKGRAY);
        ptt.setTextColor(Color.WHITE);

        JSONObject l = s.optJSONObject("link");
        StringBuilder b = new StringBuilder();
        b.append(String.format(Locale.US, "Voice  %-6s %2d kbps%s%n",
                s.optString("tier"), s.optInt("bitrate") / 1000,
                "hw".equals(s.optString("ptt_source")) ? "  [mic PTT]" : ""));
        if (l != null) {
            b.append(String.format(Locale.US, "SNR    %s   MCS %s%n",
                    num(l, "snr_db", " dB"), l.isNull("mcs") || l.optInt("mcs", -1) < 0 ? "–" : l.optInt("mcs")));
            b.append(String.format(Locale.US, "Loss   %s   peers %d%n", num(l, "loss_pct", "%"), l.optInt("peers")));
            b.append("Source ").append(l.optString("source", "none"));
            if (l.has("hd01_ok") && !l.isNull("hd01_ok") && !l.optBoolean("hd01_ok")) {
                b.append("  (HT-HD01 stats unreachable)");
            }
        }
        linkView.setText(b.toString());
        if (!volumeTouched && s.has("volume")) {
            ((SeekBar) root.findViewById(R.id.hp_volume)).setProgress(s.optInt("volume"));
            volumeLabel.setText("Speaker volume " + s.optInt("volume") + "%");
        }
    }

    @Override
    public void onTalkers(Map<Long, JSONObject> speaking) {
        if (speaking.isEmpty()) {
            talkers.setText("—");
            return;
        }
        StringBuilder b = new StringBuilder();
        for (JSONObject t : speaking.values()) {
            String name = t.isNull("callsign") ? null : t.optString("callsign", null);
            if (name == null || name.isEmpty()) name = t.optString("ip", "unknown");
            b.append("🔊 ").append(name).append('\n');
        }
        talkers.setText(b.toString().trim());
    }

    private static String num(JSONObject o, String k, String unit) {
        if (o.isNull(k)) return "–";
        double v = o.optDouble(k, Double.NaN);
        return Double.isNaN(v) ? "–" : String.format(Locale.US, "%.0f%s", v, unit);
    }
}
