package com.openmanet.halowptt.plugin;

import android.app.Activity;
import android.content.Context;
import android.content.res.Configuration;

import com.atakmap.android.maps.MapComponent;
import com.atakmap.android.maps.MapView;

import java.util.ArrayList;
import java.util.Collection;

import transapps.maps.plugin.lifecycle.Lifecycle;

/** Standard ATAK plugin lifecycle; it forwards everything to the map component. */
public class HalowPttLifecycle implements Lifecycle {
    private final Context pluginContext;
    private final Collection<MapComponent> overlays = new ArrayList<>();
    private MapView mapView;

    public HalowPttLifecycle(Context ctx) {
        this.pluginContext = ctx;
    }

    @Override
    public void onCreate(final Activity activity, final transapps.mapi.MapView transappsMapView) {
        if (transappsMapView == null || !(transappsMapView.getView() instanceof MapView)) return;
        mapView = (MapView) transappsMapView.getView();
        overlays.add(new HalowPttMapComponent());
        for (MapComponent c : overlays) c.onCreate(pluginContext, activity.getIntent(), mapView);
    }

    @Override public void onDestroy() { for (MapComponent c : overlays) c.onDestroy(pluginContext, mapView); }
    @Override public void onStart() { for (MapComponent c : overlays) c.onStart(pluginContext, mapView); }
    @Override public void onPause() { for (MapComponent c : overlays) c.onPause(pluginContext, mapView); }
    @Override public void onResume() { for (MapComponent c : overlays) c.onResume(pluginContext, mapView); }
    @Override public void onStop() { for (MapComponent c : overlays) c.onStop(pluginContext, mapView); }
    @Override public void onFinish() { }
    @Override public void onConfigurationChanged(Configuration cfg) {
        for (MapComponent c : overlays) c.onConfigurationChanged(cfg);
    }
}
