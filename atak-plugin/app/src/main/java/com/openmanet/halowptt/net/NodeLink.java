package com.openmanet.halowptt.net;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * UDP JSON link to the Pi speaker-mic node (see docs/protocol.md).
 *
 * Discovery: hello goes to the configured host (if any) and to 255.255.255.255, so a
 * Pi on the same HT-HD01 Wi-Fi is found with zero configuration. The first node to answer
 * is locked onto until it goes quiet for {@link #NODE_TIMEOUT_MS}.
 *
 * The socket is bound to the Wi-Fi network explicitly. The HT-HD01 AP has no internet, so
 * Android would otherwise route our packets out over mobile data.
 */
public final class NodeLink {
    private static final String TAG = "HalowPtt.NodeLink";
    public static final int NODE_PORT = 47100;
    private static final long HELLO_MS = 2000, PTT_REFRESH_MS = 500, NODE_TIMEOUT_MS = 5000;

    public interface Listener {
        /** All callbacks arrive on the link's background thread. */
        void onStatus(JSONObject status);
        void onTalker(JSONObject talker);
        void onConnection(boolean connected, String nodeIp);
    }

    private final Context context;
    private final Listener listener;
    private volatile DatagramSocket socket;
    private ScheduledExecutorService scheduler;
    private Thread rxThread;

    private volatile String configuredHost = "";
    private volatile String token = "";
    private volatile String uid = "", callsign = "";
    private volatile InetSocketAddress node;
    private volatile long lastHeard;
    private volatile boolean pttHeld;

    public NodeLink(Context context, Listener listener) {
        this.context = context.getApplicationContext();
        this.listener = listener;
    }

    public synchronized void start(String host, String token, String uid, String callsign) {
        stop();
        this.configuredHost = host == null ? "" : host.trim();
        this.token = token == null ? "" : token;
        this.uid = uid;
        this.callsign = callsign;
        try {
            DatagramSocket s = new DatagramSocket();
            s.setBroadcast(true);
            s.setSoTimeout(500);
            bindToWifi(s);
            socket = s;
        } catch (IOException e) {
            Log.e(TAG, "socket failed", e);
            return;
        }
        rxThread = new Thread(this::rxLoop, "halowptt-rx");
        rxThread.start();
        scheduler = Executors.newSingleThreadScheduledExecutor();
        scheduler.scheduleWithFixedDelay(this::tick, 0, PTT_REFRESH_MS, TimeUnit.MILLISECONDS);
    }

    public synchronized void stop() {
        final DatagramSocket s = socket;
        final ScheduledExecutorService ex = scheduler;
        if (pttHeld) setPtt(false); // queued on ex; must run before the socket closes
        socket = null;
        if (ex != null) {
            ex.execute(() -> { if (s != null) s.close(); });
            ex.shutdown(); // runs queued sends (the un-key) then the close, cancels periodic tick
        } else if (s != null) {
            s.close();
        }
        if (rxThread != null) rxThread.interrupt();
        scheduler = null;
        rxThread = null;
        if (node != null) {
            node = null;
            listener.onConnection(false, null);
        }
    }

    public void updateIdentity(String uid, String callsign) {
        this.uid = uid;
        this.callsign = callsign;
    }

    public boolean isConnected() { return node != null; }

    // ---- commands -----------------------------------------------------------------

    public void setPtt(boolean keyed) {
        pttHeld = keyed;
        JSONObject m = msg("ptt");
        put(m, "state", keyed ? 1 : 0);
        // send edges three times; the node also auto-releases if refreshes stop
        for (int i = 0; i < (keyed ? 1 : 3); i++) sendToNode(m);
    }

    public void talkgroup(String action, int value) {
        JSONObject m = msg("tg");
        put(m, "action", action);
        put(m, "value", value);
        sendToNode(m);
    }

    public void setVolume(int percent) {
        JSONObject m = msg("volume");
        put(m, "value", percent);
        sendToNode(m);
    }

    // ---- internals ----------------------------------------------------------------

    private long lastHello;

    private void tick() {
        long now = System.currentTimeMillis();
        if (node != null && now - lastHeard > NODE_TIMEOUT_MS) {
            Log.w(TAG, "node " + node + " went quiet");
            node = null;
            listener.onConnection(false, null);
        }
        if (pttHeld) {
            JSONObject m = msg("ptt");
            put(m, "state", 1);
            sendToNode(m);
        }
        if (now - lastHello >= HELLO_MS) {
            lastHello = now;
            JSONObject hello = msg("hello");
            put(hello, "app", "halow-ptt");
            put(hello, "uid", uid);
            put(hello, "callsign", callsign);
            if (node != null) {
                send(hello, node);
            } else {
                if (!configuredHost.isEmpty()) send(hello, new InetSocketAddress(configuredHost, NODE_PORT));
                send(hello, new InetSocketAddress("255.255.255.255", NODE_PORT));
            }
        }
    }

    private void rxLoop() {
        byte[] buf = new byte[8192];
        DatagramPacket pkt = new DatagramPacket(buf, buf.length);
        while (!Thread.currentThread().isInterrupted()) {
            DatagramSocket s = socket;
            if (s == null) return;
            try {
                pkt.setLength(buf.length);
                s.receive(pkt);
            } catch (SocketTimeoutException e) {
                continue;
            } catch (IOException e) {
                return; // socket closed
            }
            InetSocketAddress from = (InetSocketAddress) pkt.getSocketAddress();
            if (node != null && !node.equals(from)) continue; // only trust the locked node
            JSONObject m;
            try {
                m = new JSONObject(new String(buf, 0, pkt.getLength(), StandardCharsets.UTF_8));
            } catch (JSONException e) {
                continue;
            }
            if (!token.isEmpty() && !token.equals(m.optString("token"))) continue;
            lastHeard = System.currentTimeMillis();
            if (node == null) {
                node = from;
                Log.i(TAG, "locked onto node " + from);
                listener.onConnection(true, from.getAddress().getHostAddress());
            }
            String type = m.optString("type");
            if ("status".equals(type)) listener.onStatus(m);
            else if ("talker".equals(type)) listener.onTalker(m);
        }
    }

    private JSONObject msg(String type) {
        JSONObject m = new JSONObject();
        put(m, "v", 1);
        put(m, "type", type);
        if (!token.isEmpty()) put(m, "token", token);
        return m;
    }

    private static void put(JSONObject o, String k, Object v) {
        try { o.put(k, v); } catch (JSONException ignored) { }
    }

    private void sendToNode(JSONObject m) {
        InetSocketAddress n = node;
        if (n != null) send(m, n);
    }

    private void send(final JSONObject m, final InetSocketAddress to) {
        final DatagramSocket s = socket;
        if (s == null) return;
        // Never touch the network on the UI thread (StrictMode). PTT edges come from the UI.
        Runnable r = () -> {
            try {
                InetSocketAddress dest = to.isUnresolved()
                        ? new InetSocketAddress(InetAddress.getByName(to.getHostString()), to.getPort())
                        : to;
                byte[] b = m.toString().getBytes(StandardCharsets.UTF_8);
                s.send(new DatagramPacket(b, b.length, dest));
            } catch (IOException e) {
                Log.d(TAG, "send to " + to + " failed: " + e.getMessage());
            }
        };
        ScheduledExecutorService ex = scheduler;
        if (ex != null && !ex.isShutdown()) {
            try { ex.execute(r); } catch (Exception e) { /* shutting down */ }
        }
    }

    private void bindToWifi(DatagramSocket s) {
        ConnectivityManager cm = (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
        if (cm == null) return;
        for (Network n : cm.getAllNetworks()) {
            NetworkCapabilities caps = cm.getNetworkCapabilities(n);
            if (caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                try {
                    n.bindSocket(s);
                    Log.i(TAG, "bound to Wi-Fi network " + n);
                } catch (IOException e) {
                    Log.w(TAG, "bindSocket failed", e);
                }
                return;
            }
        }
        Log.w(TAG, "no Wi-Fi network found; is the phone joined to the HT-HD01?");
    }
}
