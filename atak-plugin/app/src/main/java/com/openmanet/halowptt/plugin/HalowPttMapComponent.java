package com.openmanet.halowptt.plugin;

import android.content.Context;
import android.content.Intent;

import com.atakmap.android.dropdown.DropDownMapComponent;
import com.atakmap.android.ipc.AtakBroadcast.DocumentedIntentFilter;
import com.atakmap.android.maps.MapView;
import com.openmanet.halowptt.R;
import com.openmanet.halowptt.ui.HalowPttDropDownReceiver;

public class HalowPttMapComponent extends DropDownMapComponent {
    private HalowPttController controller;
    private HalowPttDropDownReceiver receiver;

    @Override
    public void onCreate(final Context context, Intent intent, final MapView view) {
        context.setTheme(R.style.ATAKPluginTheme);
        super.onCreate(context, intent, view);

        controller = new HalowPttController(view);
        controller.start(); // link and map rings run even while the panel is closed

        receiver = new HalowPttDropDownReceiver(view, context, controller);
        DocumentedIntentFilter filter = new DocumentedIntentFilter();
        filter.addAction(HalowPttDropDownReceiver.SHOW, "Show the HaLow PTT panel");
        registerDropDownReceiver(receiver, filter);
    }

    @Override
    protected void onDestroyImpl(Context context, MapView view) {
        if (controller != null) controller.dispose();
        super.onDestroyImpl(context, view);
    }
}
