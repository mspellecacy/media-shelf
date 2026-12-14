package local.mediashelf;

import android.app.*;
import android.content.*;
import android.net.Uri;
import android.os.Bundle;
import android.view.*;
import android.widget.*;

public class Player extends Activity {
    VideoView video;
    int position;
    boolean resume=true;
    public void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
        Uri uri=getIntent().getData();
        video=new VideoView(this);
        FrameLayout frame=new FrameLayout(this);
        frame.addView(video,new FrameLayout.LayoutParams(-1,-1,Gravity.CENTER));
        setContentView(frame);
        MediaController controls=new MediaController(this);
        video.setMediaController(controls);
        if(b!=null){ position=b.getInt("position"); resume=b.getBoolean("resume",true); }
        video.setOnPreparedListener(mp->{ if(position>0) video.seekTo(position); if(resume) video.start(); });
        video.setOnErrorListener((mp,what,extra)->{
            new AlertDialog.Builder(this).setTitle("Playback unavailable")
                .setMessage("Check the server connection or try another player for this format.")
                .setPositiveButton("Open with…",(d,w)->Players.choose(this,uri,false,this::finish))
                .setNegativeButton("Back",(d,w)->finish()).setOnCancelListener(d->finish()).show();
            return true;
        });
        video.setVideoURI(uri);
    }
    protected void onPause(){ position=video.getCurrentPosition(); resume=video.isPlaying(); video.pause(); super.onPause(); }
    protected void onResume(){ super.onResume(); if(resume && video!=null) video.start(); }
    protected void onSaveInstanceState(Bundle b){ super.onSaveInstanceState(b); b.putInt("position",position); b.putBoolean("resume",resume); }
}
