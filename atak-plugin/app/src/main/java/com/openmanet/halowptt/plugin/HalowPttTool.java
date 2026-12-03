package com.openmanet.halowptt.plugin;

import android.content.Context;

import com.atak.plugins.impl.AbstractPluginTool;
import com.openmanet.halowptt.R;
import com.openmanet.halowptt.ui.HalowPttDropDownReceiver;

import gov.tak.api.util.Disposable;

/** Toolbar button that opens the panel. */
public class HalowPttTool extends AbstractPluginTool implements Disposable {
    public HalowPttTool(Context context) {
        super(context,
                context.getString(R.string.app_name),
                context.getString(R.string.app_name),
                context.getResources().getDrawable(R.drawable.ic_halowptt),
                HalowPttDropDownReceiver.SHOW);
    }

    @Override
    public void dispose() { }
}
