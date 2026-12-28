package in.highwaysaathi.app;

import android.os.Bundle;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        // Our own plugin: call audio mode, headset and loudspeaker routing for voice calls.
        registerPlugin(SaathiAudioPlugin.class);
        // Music for the road: play from search in the driver's music app, media keys.
        registerPlugin(SaathiMusicPlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
    }
}
