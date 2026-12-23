package in.highwaysaathi.app;

import android.Manifest;
import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.AutomaticGainControl;
import android.media.audiofx.NoiseSuppressor;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

/**
 * Puts the phone in "voice call" audio mode for a Voqalize call, the way a phone call app does.
 *
 * <p>In a truck cab this is what matters most for the microphone:
 * <ul>
 *   <li>Voice-communication mode turns on the phone's own call processing: echo cancelling
 *       (so the co-pilot does not hear itself from the speaker), noise suppression and gain
 *       control, tuned by the phone maker for calls. The WebView's microphone (Chromium) is
 *       opened with echo cancellation, noise suppression and gain control requested as well.</li>
 *   <li>A Bluetooth or wired headset, when one is connected, carries both the microphone and
 *       the voice. A headset mic a few centimetres from the mouth hears the driver far above
 *       the engine; nothing in software comes close to that.</li>
 *   <li>Without a headset the voice goes to the loudspeaker, not the earpiece: the phone sits
 *       on the dashboard, not at the driver's ear.</li>
 * </ul>
 * A headset plugged in or switched on mid-call is picked up at once (and dropped when it goes).
 */
@CapacitorPlugin(
    name = "SaathiAudio",
    permissions = { @Permission(strings = { Manifest.permission.BLUETOOTH_CONNECT }, alias = "bluetooth") }
)
public class SaathiAudioPlugin extends Plugin {

    private AudioManager am;
    private AudioFocusRequest focus;
    private AudioDeviceCallback deviceCallback;
    private boolean inCall = false;
    private String route = "off";
    private String device = "";

    @Override
    public void load() {
        am = (AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE);
    }

    /** Start call audio. Asks for the Bluetooth permission first on Android 12+ (needed to use a headset). */
    @PluginMethod
    public void startCall(PluginCall call) {
        if (Build.VERSION.SDK_INT >= 31 && getPermissionState("bluetooth") != PermissionState.GRANTED) {
            requestPermissionForAlias("bluetooth", call, "afterBluetoothPermission");
            return;
        }
        begin(call);
    }

    @PermissionCallback
    private void afterBluetoothPermission(PluginCall call) {
        begin(call); // with or without it: no headset just means the loudspeaker
    }

    private void begin(PluginCall call) {
        try {
            inCall = true;
            AudioAttributes attrs = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build();
            focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(attrs)
                .setOnAudioFocusChangeListener(change -> { })
                .build();
            am.requestAudioFocus(focus);
            am.setMode(AudioManager.MODE_IN_COMMUNICATION);
            applyRoute();
            if (deviceCallback == null) {
                deviceCallback = new AudioDeviceCallback() {
                    @Override
                    public void onAudioDevicesAdded(AudioDeviceInfo[] added) { rerouteAndTell(); }

                    @Override
                    public void onAudioDevicesRemoved(AudioDeviceInfo[] removed) { rerouteAndTell(); }
                };
                am.registerAudioDeviceCallback(deviceCallback, new Handler(Looper.getMainLooper()));
            }
            call.resolve(status());
        } catch (Exception e) {
            call.reject("call audio failed: " + e.getMessage());
        }
    }

    /** Pick the route again (the WebView may change the audio mode when its microphone opens). */
    @PluginMethod
    public void refresh(PluginCall call) {
        if (inCall) {
            if (am.getMode() != AudioManager.MODE_IN_COMMUNICATION) am.setMode(AudioManager.MODE_IN_COMMUNICATION);
            applyRoute();
        }
        call.resolve(status());
    }

    @PluginMethod
    public void stopCall(PluginCall call) {
        inCall = false;
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                am.clearCommunicationDevice();
            } else {
                if (am.isBluetoothScoOn()) {
                    am.setBluetoothScoOn(false);
                    am.stopBluetoothSco();
                }
                am.setSpeakerphoneOn(false);
            }
            am.setMode(AudioManager.MODE_NORMAL);
            if (focus != null) am.abandonAudioFocusRequest(focus);
            if (deviceCallback != null) am.unregisterAudioDeviceCallback(deviceCallback);
        } catch (Exception ignored) {
        }
        deviceCallback = null;
        route = "off";
        device = "";
        call.resolve(status());
    }

    @PluginMethod
    public void status(PluginCall call) {
        call.resolve(status());
    }

    private void rerouteAndTell() {
        if (!inCall) return;
        applyRoute();
        notifyListeners("route", status());
    }

    /** Lower is better: a headset first, then the loudspeaker; never the earpiece. */
    private static int rank(int type) {
        if (type == AudioDeviceInfo.TYPE_BLE_HEADSET) return 0;
        if (type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) return 1;
        if (type == AudioDeviceInfo.TYPE_WIRED_HEADSET || type == AudioDeviceInfo.TYPE_USB_HEADSET) return 2;
        if (type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) return 3;
        return 9;
    }

    private static String kind(int type) {
        if (type == AudioDeviceInfo.TYPE_BLE_HEADSET || type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) return "bluetooth";
        if (type == AudioDeviceInfo.TYPE_WIRED_HEADSET || type == AudioDeviceInfo.TYPE_USB_HEADSET) return "wired";
        if (type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) return "speaker";
        return "other";
    }

    private void applyRoute() {
        if (Build.VERSION.SDK_INT >= 31) {
            AudioDeviceInfo pick = null;
            int best = 99;
            for (AudioDeviceInfo d : am.getAvailableCommunicationDevices()) {
                int r = rank(d.getType());
                if (r < best) {
                    best = r;
                    pick = d;
                }
            }
            if (pick != null && best < 9) {
                am.setCommunicationDevice(pick);
                route = kind(pick.getType());
                device = String.valueOf(pick.getProductName());
            } else {
                route = "default";
                device = "";
            }
            return;
        }
        // Android 8 to 11: the older calls.
        boolean bt = false, wired = false;
        for (AudioDeviceInfo d : am.getDevices(AudioManager.GET_DEVICES_INPUTS)) {
            if (d.getType() == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) bt = true;
            if (d.getType() == AudioDeviceInfo.TYPE_WIRED_HEADSET || d.getType() == AudioDeviceInfo.TYPE_USB_HEADSET) wired = true;
        }
        if (bt) {
            am.setSpeakerphoneOn(false);
            am.startBluetoothSco();
            am.setBluetoothScoOn(true);
            route = "bluetooth";
        } else {
            if (am.isBluetoothScoOn()) {
                am.setBluetoothScoOn(false);
                am.stopBluetoothSco();
            }
            am.setSpeakerphoneOn(!wired);
            route = wired ? "wired" : "speaker";
        }
        device = "";
    }

    private JSObject status() {
        JSObject o = new JSObject();
        o.put("inCall", inCall);
        o.put("route", route);
        o.put("device", device);
        o.put("callMode", am != null && am.getMode() == AudioManager.MODE_IN_COMMUNICATION);
        // What the phone itself offers for call audio (the maker's echo canceller and noise suppressor).
        o.put("echoCanceller", AcousticEchoCanceler.isAvailable());
        o.put("noiseSuppressor", NoiseSuppressor.isAvailable());
        o.put("gainControl", AutomaticGainControl.isAvailable());
        o.put("bluetoothPermission", Build.VERSION.SDK_INT < 31 || getPermissionState("bluetooth") == PermissionState.GRANTED);
        return o;
    }
}
