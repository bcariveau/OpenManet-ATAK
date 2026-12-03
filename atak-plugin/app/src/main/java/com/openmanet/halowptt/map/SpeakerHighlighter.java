package com.openmanet.halowptt.map;

import android.graphics.Color;
import android.os.Handler;
import android.os.Looper;

import com.atakmap.android.maps.Circle;
import com.atakmap.android.maps.MapGroup;
import com.atakmap.android.maps.MapItem;
import com.atakmap.android.maps.MapView;
import com.atakmap.android.maps.PointMapItem;
import com.atakmap.android.maps.Shape;
import com.atakmap.coremap.maps.coords.GeoPointMetaData;

import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;

/**
 * Draws a pulsing ring around a teammate's map icon while they transmit.
 *
 * Ring size is set in screen pixels and converted to metres each frame, so it looks the
 * same at any zoom. The ring follows the marker if it moves. Main thread only.
 *
 * VERIFY against your SDK's javadoc: Circle constructor/setters and MapView.getMapResolution().
 * These are long-standing ATAK APIs, but this file was written without the SDK at hand.
 */
public final class SpeakerHighlighter {
    private static final long FRAME_MS = 50, PERIOD_MS = 900;
    private static final float MIN_PX = 22, MAX_PX = 60;
    private static final int RING_COLOR = Color.rgb(0, 230, 118);

    private final MapView mapView;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Map<String, Circle> rings = new HashMap<>();
    private MapGroup group;
    private final long epoch = System.currentTimeMillis();

    public SpeakerHighlighter(MapView mapView) {
        this.mapView = mapView;
    }

    /** Safe to call from any thread. */
    public void setSpeaking(final String uid, final boolean speaking) {
        if (uid == null) return;
        handler.post(() -> {
            if (speaking) start(uid); else stop(uid);
        });
    }

    public void dispose() {
        handler.post(() -> {
            for (String uid : rings.keySet().toArray(new String[0])) stop(uid);
            if (group != null && group.getParentGroup() != null) group.getParentGroup().removeGroup(group);
            group = null;
        });
    }

    private MapGroup group() {
        if (group == null) {
            group = mapView.getRootGroup().addGroup("HaLow PTT Speakers");
        }
        return group;
    }

    private PointMapItem marker(String uid) {
        MapItem item = mapView.getRootGroup().deepFindUID(uid);
        return item instanceof PointMapItem ? (PointMapItem) item : null;
    }

    private void start(String uid) {
        if (rings.containsKey(uid)) return;
        PointMapItem m = marker(uid);
        if (m == null) return; // teammate not on our map (yet)
        Circle c = new Circle(GeoPointMetaData.wrap(m.getPoint()), 1);
        c.setStyle(Shape.STYLE_STROKE_MASK);
        c.setStrokeWeight(4);
        c.setStrokeColor(RING_COLOR);
        c.setClickable(false);
        c.setMetaBoolean("addToObjList", false);
        c.setMetaBoolean("nevercot", true);
        group().addItem(c);
        rings.put(uid, c);
        if (rings.size() == 1) handler.post(animator);
    }

    private void stop(String uid) {
        Circle c = rings.remove(uid);
        if (c != null && group != null) group.removeItem(c);
    }

    private final Runnable animator = new Runnable() {
        @Override
        public void run() {
            if (rings.isEmpty()) return;
            float phase = ((System.currentTimeMillis() - epoch) % PERIOD_MS) / (float) PERIOD_MS;
            double metresPerPx = mapView.getMapResolution();
            double radius = (MIN_PX + (MAX_PX - MIN_PX) * phase) * metresPerPx;
            int alpha = (int) (255 * (1 - phase));
            int color = Color.argb(alpha, Color.red(RING_COLOR), Color.green(RING_COLOR), Color.blue(RING_COLOR));
            Iterator<Map.Entry<String, Circle>> it = rings.entrySet().iterator();
            while (it.hasNext()) {
                Map.Entry<String, Circle> e = it.next();
                PointMapItem m = marker(e.getKey());
                if (m == null) { // marker removed from the map
                    if (group != null) group.removeItem(e.getValue());
                    it.remove();
                    continue;
                }
                Circle c = e.getValue();
                c.setCenterPoint(GeoPointMetaData.wrap(m.getPoint()));
                c.setRadius(radius);
                c.setStrokeColor(color);
            }
            handler.postDelayed(this, FRAME_MS);
        }
    };
}
