package local.mediashelf;

import android.app.*;
import android.content.*;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.*;
import android.icu.text.RuleBasedCollator;
import android.net.Uri;
import android.os.Bundle;
import android.text.*;
import android.text.format.Formatter;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.concurrent.*;
import jcifs.smb.SmbFile;
import org.json.JSONObject;

public class Shelf extends Activity {
    static final int BG=0xff0e1512, PANEL=0xff18241f, CONTROL=0xff1f2e27, TEXT=0xfff0f5ed, MUTED=0xffa9bbb1,
            ACCENT=0xffb8f2c4, ROW_FOCUS=0xff2a5a45;
    static final String[] ORDERS={"Title A–Z","Title Z–A","Newest first","Oldest first","Largest first","Smallest first"};
    final ExecutorService io=Executors.newSingleThreadExecutor();
    final List<Item> entries=new ArrayList<>(), visible=new ArrayList<>();
    final Map<String,Integer> positions=new HashMap<>();
    final Map<String,String> genres=new HashMap<>();  // genre filter per folder, so Back returns to the same list
    final RuleBasedCollator titles=(RuleBasedCollator)android.icu.text.Collator.getInstance(Locale.getDefault());
    String path;
    int sort, generation;
    boolean loaded, television, held;
    TextView heading,crumb,status,paneTitle,paneMeta,paneText;
    ImageView paneImage;
    Button movies,tv,sortButton,genreButton;
    EditText filter;
    ListView list;
    Rows adapter;
    Thumbnails thumbnails;
    Replica replica;

    static class Item {
        final Thumbnails.Dir dir;
        final String name, path;
        String cover;
        final boolean folder;
        final long date,size;
        Item(Thumbnails.Dir dir,SmbFile f) throws Exception {
            this.dir=dir;
            name=f.getName().replaceFirst("/$","");
            path=dir.path+"/"+name;
            folder=f.isDirectory(); date=f.lastModified(); size=folder?0:f.length();
        }
        Item(Thumbnails.Dir dir,org.json.JSONArray row) throws Exception {
            this.dir=dir;
            name=row.getString(0); path=dir.path+"/"+name;
            folder=row.getBoolean(1); date=row.getLong(2); size=row.getLong(3);
            cover=row.isNull(4)?null:row.getString(4);
            dir.restore(name,row.optJSONObject(5),row.getBoolean(6),row.getBoolean(7));
        }
        JSONObject meta(){JSONObject e=dir.get(name); return e!=null&&!e.optString("title").isEmpty()?e:null;}
        String title(){
            JSONObject m=meta(); if(m==null)return folder?name:Thumbnails.stem(name);
            String y=m.optString("year"); return m.optString("title")+(y.isEmpty()?"":" ("+y+")");
        }
        List<String> genres(){
            JSONObject m=meta(); org.json.JSONArray a=m==null?null:m.optJSONArray("genres");
            List<String> g=new ArrayList<>(); for(int i=0;a!=null&&i<a.length();i++)g.add(a.optString(i)); return g;
        }
        /** TMDB runtime ("2h 12m"); a show gives its seasons, and with full its episode length too. */
        String length(boolean full){
            JSONObject m=meta(); if(m==null)return "";
            int run=m.optInt("runtime"), seasons=m.optInt("seasons");
            String time=run<=0?"":run<60?run+"m":run/60+"h"+(run%60==0?"":" "+run%60+"m");
            if(seasons<=0)return time;
            String s=seasons+(seasons==1?" season":" seasons");
            return full&&!time.isEmpty()?s+"   ·   "+time+" episodes":s;
        }
    }
    int dp(int n){return Math.round(getResources().getDisplayMetrics().density*n);}
    TextView label(String s,int sp,int color){
        TextView t=new TextView(this); t.setText(s); t.setTextSize(sp); t.setTextColor(color); return t;
    }
    GradientDrawable box(int fill,int stroke){
        GradientDrawable g=new GradientDrawable(); g.setColor(fill); g.setCornerRadius(dp(10));
        if(stroke!=0)g.setStroke(dp(3),stroke); return g;
    }
    StateListDrawable states(Drawable focused,Drawable selected,Drawable normal){
        StateListDrawable s=new StateListDrawable();
        s.addState(new int[]{android.R.attr.state_focused},focused);
        s.addState(new int[]{android.R.attr.state_pressed},focused);
        s.addState(new int[]{android.R.attr.state_selected},selected);
        s.addState(new int[]{},normal); return s;
    }
    /** Focused controls turn solid mint with dark text so the remote's position is obvious. */
    <T extends TextView> T control(T v){
        v.setBackground(states(box(ACCENT,0),box(CONTROL,ACCENT),box(CONTROL,0)));
        v.setTextColor(new ColorStateList(new int[][]{{android.R.attr.state_focused},{android.R.attr.state_selected},{}},
                new int[]{BG,ACCENT,TEXT}));
        v.setPadding(dp(18),dp(10),dp(18),dp(10)); v.setTextSize(16);
        return v;
    }
    Button button(String s,Runnable action){
        Button b=control(new Button(this)); b.setAllCaps(false); b.setText(s); b.setStateListAnimator(null);
        b.setOnClickListener(v->action.run()); return b;
    }
    LinearLayout.LayoutParams gap(int w,int h,float weight){
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(w,h,weight); p.setMarginStart(dp(10)); return p;
    }
    public void onCreate(Bundle state){
        super.onCreate(state);
        television=(getResources().getConfiguration().uiMode & android.content.res.Configuration.UI_MODE_TYPE_MASK)
                ==android.content.res.Configuration.UI_MODE_TYPE_TELEVISION;
        titles.setNumericCollation(true); titles.setStrength(android.icu.text.Collator.SECONDARY);
        path=state==null?getPreferences(0).getString("path","movies"):state.getString("path","movies");
        String asked=getIntent().getStringExtra("path");  // adb: am start -n local.mediashelf/.Shelf --es path tv/Firefly
        if(state==null&&asked!=null&&(asked.equals("movies")||asked.equals("tv")||asked.startsWith("movies/")||asked.startsWith("tv/")))path=asked;
        sort=getPreferences(0).getInt("sort",0);
        getWindow().setStatusBarColor(BG); getWindow().setNavigationBarColor(BG);
        LinearLayout page=new LinearLayout(this); page.setOrientation(LinearLayout.VERTICAL); page.setBackgroundColor(BG);
        page.setPadding(dp(television?48:16),dp(television?24:12),dp(television?48:16),dp(television?20:0)); setContentView(page);

        LinearLayout header=new LinearLayout(this); header.setGravity(Gravity.CENTER_VERTICAL); page.addView(header);
        heading=label("",television?32:26,TEXT); heading.setTypeface(Typeface.DEFAULT,Typeface.BOLD);
        header.addView(heading,new LinearLayout.LayoutParams(0,-2,1));
        movies=button("Movies",()->go("movies")); tv=button("TV shows",()->go("tv"));
        header.addView(movies,gap(-2,-2,0)); header.addView(tv,gap(-2,-2,0));

        LinearLayout tools=new LinearLayout(this); tools.setGravity(Gravity.CENTER_VERTICAL); tools.setPadding(0,dp(12),0,dp(6)); page.addView(tools);
        filter=control(new EditText(this)); filter.setSingleLine(); filter.setHint("Search this folder"); filter.setHintTextColor(MUTED);
        tools.addView(filter,new LinearLayout.LayoutParams(0,-2,1));
        genreButton=button("",this::chooseGenre); genreButton.setVisibility(View.GONE);
        tools.addView(genreButton,gap(-2,-2,0));
        sortButton=button("",()->new AlertDialog.Builder(this).setTitle("Sort this folder")
            .setSingleChoiceItems(ORDERS,sort,(d,w)->{sort=w;getPreferences(0).edit().putInt("sort",w).apply(); render();d.dismiss();}).show());
        tools.addView(sortButton,gap(-2,-2,0));
        tools.addView(button("Refresh",()->load(true)),gap(-2,-2,0));
        if(television)tools.addView(button("About",this::about),gap(-2,-2,0));
        filter.addTextChangedListener(new TextWatcher(){
            public void beforeTextChanged(CharSequence s,int a,int c,int n){} public void afterTextChanged(Editable e){}
            public void onTextChanged(CharSequence s,int a,int b,int c){if(loaded) render();}
        });
        LinearLayout info=new LinearLayout(this); info.setPadding(0,dp(4),0,dp(8)); page.addView(info);
        crumb=label("",15,ACCENT); crumb.setSingleLine(); crumb.setEllipsize(TextUtils.TruncateAt.START);
        info.addView(crumb,new LinearLayout.LayoutParams(0,-2,1));
        status=label("",15,MUTED); info.addView(status);
        if(!television){  // no room beside the buttons on a phone
            TextView about=label("About",15,ACCENT); about.setPadding(dp(16),0,0,0); about.setOnClickListener(v->about()); info.addView(about);
        }

        LinearLayout body=new LinearLayout(this); page.addView(body,new LinearLayout.LayoutParams(-1,0,1));
        thumbnails=new Thumbnails(this,()->{adapter.notifyDataSetChanged(); showDetail(selected());});
        list=new ListView(this); adapter=new Rows(); list.setAdapter(adapter);
        list.setSelector(new ColorDrawable(0)); list.setDivider(new ColorDrawable(0)); list.setDividerHeight(dp(6));
        list.setItemsCanFocus(false); list.setClipToPadding(false); list.setPadding(dp(4),dp(4),dp(4),dp(4));
        body.addView(list,new LinearLayout.LayoutParams(0,-1,television?1.25f:1));
        list.setRecyclerListener(row->thumbnails.unbind(((MediaRow)row).image));
        list.setOnItemClickListener((l,v,i,id)->{Item e=visible.get(i); if(e.folder) go(path+"/"+e.name); else play(e,false);});
        list.setOnItemLongClickListener((l,v,i,id)->{Item e=visible.get(i); if(e.folder)return false; play(e,true);return true;});
        // Handle OK/Enter directly: ListView sometimes drops the click after its data is swapped.
        list.setOnKeyListener((v,code,ev)->{
            if(code!=KeyEvent.KEYCODE_DPAD_CENTER&&code!=KeyEvent.KEYCODE_ENTER)return false;
            Item e=selected();
            if(ev.getAction()==KeyEvent.ACTION_DOWN){
                if(ev.getRepeatCount()==0)held=false;
                else if(!held&&(ev.getFlags()&KeyEvent.FLAG_LONG_PRESS)!=0&&e!=null&&!e.folder){held=true;play(e,true);}
            }else if(ev.getAction()==KeyEvent.ACTION_UP&&!held&&!ev.isCanceled()&&e!=null){
                if(e.folder)go(path+"/"+e.name);else play(e,false);
            }
            return true;
        });
        list.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener(){
            public void onItemSelected(AdapterView<?> p,View v,int i,long id){showDetail(i<visible.size()?visible.get(i):null);}
            public void onNothingSelected(AdapterView<?> p){}
        });
        if(television){
            LinearLayout pane=new LinearLayout(this); pane.setOrientation(LinearLayout.VERTICAL);
            pane.setBackground(box(PANEL,0)); pane.setPadding(dp(22),dp(22),dp(22),dp(22));
            LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(0,-1,1); lp.setMarginStart(dp(24)); body.addView(pane,lp);
            paneImage=new ImageView(this); paneImage.setScaleType(ImageView.ScaleType.FIT_CENTER);
            pane.addView(paneImage,new LinearLayout.LayoutParams(-1,0,1));  // image takes what the text leaves
            paneTitle=label("",24,TEXT); paneTitle.setTypeface(Typeface.DEFAULT,Typeface.BOLD); paneTitle.setPadding(0,dp(16),0,dp(4));
            paneTitle.setMaxLines(2); paneTitle.setEllipsize(TextUtils.TruncateAt.END);
            paneMeta=label("",16,ACCENT); paneText=label("",16,MUTED); paneText.setPadding(0,dp(12),0,0);
            paneText.setLineSpacing(0,1.15f); paneText.setEllipsize(TextUtils.TruncateAt.END); paneText.setMaxLines(6);
            pane.addView(paneTitle); pane.addView(paneMeta); pane.addView(paneText);
            getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN);
        }
        page.setFocusableInTouchMode(true);
        if(!television) page.requestFocus();
        if(state!=null)filter.setText(state.getString("query",""));
        replica=new Replica(this);
        // On first install check for a published library before starting live enrichment.
        if(!replica.installed())io.execute(()->replica.sync());
        else new Thread(()->{
            if(replica.sync())runOnUiThread(()->{if(!isDestroyed()&&!isFinishing())load();});
        },"catalog-sync").start();
        load();
    }
    /** Credits TMDB, with the notice and logo its terms ask for in anything that uses its API. */
    void about(){
        LinearLayout box=new LinearLayout(this); box.setOrientation(LinearLayout.VERTICAL); box.setPadding(dp(24),dp(20),dp(24),0);
        ImageView logo=new ImageView(this); logo.setContentDescription("TMDB");
        logo.setImageResource(getResources().getIdentifier("tmdb","drawable",getPackageName()));
        box.addView(logo,new LinearLayout.LayoutParams(dp(154),dp(20)));
        TextView text=label("Titles, synopses, ratings and posters come from TMDB (themoviedb.org). This application uses TMDB and the "+
                "TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.",16,MUTED);
        text.setPadding(0,dp(14),0,0); box.addView(text);
        new AlertDialog.Builder(this).setTitle("Media Shelf").setView(box).setPositiveButton("Close",null).show();
    }
    Item selected(){int i=list.getSelectedItemPosition(); return i>=0&&i<visible.size()?visible.get(i):null;}
    String size(Item e){return e.folder?"Folder":Formatter.formatShortFileSize(this,e.size);}
    void showDetail(Item e){
        if(paneTitle==null)return;
        if(e==null){paneTitle.setText("");paneMeta.setText("");paneText.setText("");paneImage.setImageDrawable(null);thumbnails.unbind(paneImage);return;}
        JSONObject m=e.meta();
        paneTitle.setText(e.title());
        StringBuilder line=new StringBuilder();
        List<String> about=new ArrayList<>();
        if(m!=null&&m.optDouble("rating",0)>0)about.add(String.format(Locale.US,"★ %.1f",m.optDouble("rating")));
        String length=e.length(true); if(!length.isEmpty())about.add(length);
        List<String> kinds=e.genres(); if(!kinds.isEmpty())about.add(String.join(", ",kinds));
        if(!about.isEmpty())line.append(String.join("   ·   ",about)).append('\n');
        if(m!=null){  // The cleaned-up title drops "[2160p] [Director's Cut]"; show them here to tell copies apart.
            java.util.regex.Matcher tag=java.util.regex.Pattern.compile("\\[([^\\]]+)\\]").matcher(e.name);
            while(tag.find())line.append(tag.group(1)).append("   ·   ");
        }
        line.append(size(e)).append("   ·   ").append(android.text.format.DateFormat.getMediumDateFormat(this).format(new Date(e.date)));
        paneMeta.setText(line);
        String overview=m==null?"":m.optString("overview");
        paneText.setText(overview.isEmpty()?(m==null?e.name:""):overview);
        thumbnails.bind(paneImage,e,true);
    }
    /** OK plays with the player chosen with "Always" (the picker until there is one); a long press always asks. */
    void play(Item e,boolean choose){
        Uri uri=Library.uri(path+"/"+e.name).buildUpon().appendQueryParameter("size",Long.toString(e.size)).build();
        if(choose)Players.choose(this,uri,true,null); else Players.play(this,uri);
    }
    void go(String next){
        int at=list.getSelectedItemPosition(); if(at>=0)positions.put(path,at);
        path=next; loaded=false;filter.setText("");getPreferences(0).edit().putString("path",path).apply();load();
    }
    void load(){load(false);}
    void load(boolean refresh){
        final int ticket=++generation;
        final String folder=path;
        thumbnails.cancelAll();
        boolean isTv=path.equals("tv")||path.startsWith("tv/");
        movies.setSelected(!isTv); tv.setSelected(isTv);
        heading.setText(isTv?"TV shows":"Movies");
        int slash=path.indexOf('/');
        crumb.setText(slash<0?"":path.substring(slash+1).replace("/","  ›  ")); sortButton.setText(ORDERS[sort]+" ▾");
        loaded=false; entries.clear();visible.clear();adapter.notifyDataSetChanged();showDetail(null);status.setText("Opening folder…");
        io.execute(()->{
            try {
                LocalCatalog local=LocalCatalog.get(this);
                if(refresh)replica.sync();
                List<Item> cached=replica.read(folder,local);
                if(cached==null&&!refresh)cached=local.read(folder);
                List<Item> found=cached!=null?cached:scan(folder,local);
                runOnUiThread(()->{
                    if(ticket!=generation)return;
                    entries.addAll(found);loaded=true;render();
                    Integer at=positions.get(folder);
                    list.setSelection(at==null?0:Math.min(at,Math.max(0,visible.size()-1)));
                    if(television&&!visible.isEmpty())list.requestFocus();
                    list.post(()->showDetail(selected()));
                });
            }catch(Exception e){runOnUiThread(()->{if(ticket==generation)status.setText("Couldn’t open "+Nas.HOST+". Check Wi-Fi and press Refresh. ("+e.getClass().getSimpleName()+")");});}
        });
    }
    List<Item> scan(String folder,LocalCatalog local) throws Exception {
        List<Item> found=new ArrayList<>();
        Map<String,String> images=new HashMap<>();
        try(SmbFile dir=Library.open(folder,true)){
            Thumbnails.Dir cache=new Thumbnails.Dir(folder,local);
            for(SmbFile file:dir.listFiles()){
                try(SmbFile f=file){
                    String n=f.getName();
                    if(n.startsWith("."))continue;
                    if(n.endsWith("/") || Library.video(n)) found.add(new Item(cache,f));
                    else Thumbnails.indexImage(images,n);
                }
            }
            for(Item item:found){
                String base=item.folder?item.name:Thumbnails.stem(item.name);
                String cover=Thumbnails.matchingImage(images,base+"-thumb",base+"-poster",base);
                if(cover!=null)item.cover=folder+"/"+cover;
            }
            local.store(cache,found);
            return found;
        }
    }
    /** Genres come from TMDB, so only top-level titles have them; the button shows where any entry does. */
    void chooseGenre(){
        TreeMap<String,Integer> counts=new TreeMap<>(titles);
        for(Item e:entries)for(String g:e.genres())counts.merge(g,1,Integer::sum);
        List<String> names=new ArrayList<>(), labels=new ArrayList<>();
        names.add(null); labels.add("All genres ("+entries.size()+")");
        String current=genres.get(path); int checked=0;
        for(Map.Entry<String,Integer> c:counts.entrySet()){
            if(c.getKey().equals(current))checked=names.size();
            names.add(c.getKey()); labels.add(c.getKey()+" ("+c.getValue()+")");
        }
        new AlertDialog.Builder(this).setTitle("Show genre").setSingleChoiceItems(labels.toArray(new String[0]),checked,(d,w)->{
            String g=names.get(w); if(g==null)genres.remove(path); else genres.put(path,g);
            render(); list.setSelection(0); list.post(()->showDetail(selected())); d.dismiss();
        }).show();
    }
    void render(){
        String q=filter.getText().toString().trim().toLowerCase(Locale.ROOT), genre=genres.get(path);
        visible.clear();
        boolean anyGenres=false;
        for(Item e:entries){
            List<String> g=e.genres(); anyGenres|=!g.isEmpty();
            if(genre!=null&&!g.contains(genre))continue;
            if(e.name.toLowerCase(Locale.ROOT).contains(q)||e.title().toLowerCase(Locale.ROOT).contains(q))visible.add(e);
        }
        genreButton.setText((genre==null?"All genres":genre)+" ▾");
        genreButton.setVisibility(anyGenres||genre!=null?View.VISIBLE:View.GONE);
        visible.sort((a,b)->{
            if(a.folder!=b.folder)return a.folder?-1:1;
            int n=titles.compare(a.title(),b.title());
            switch(sort){
                case 1:return -n;
                case 2:case 3:int d=Long.compare(a.date,b.date); if(d!=0)return sort==2?-d:d;break;
                case 4:case 5:int z=Long.compare(a.size,b.size); if(z!=0)return sort==4?-z:z;break;
            }
            return n;
        });
        status.setText((visible.isEmpty()?(q.isEmpty()?"No videos or folders here":"No matches in this folder"):
                visible.size()+(visible.size()==1?" item":" items"))+(Thumbnails.readOnly?"   ·   previews not saved (share is read-only)":""));
        sortButton.setText(ORDERS[sort]+" ▾");adapter.notifyDataSetChanged();
    }
    class MediaRow extends LinearLayout {
        final ImageView image;
        final TextView title, detail;
        MediaRow(){
            super(Shelf.this);
            setGravity(Gravity.CENTER_VERTICAL);
            setPadding(dp(10),dp(8),dp(12),dp(8));
            // ListView marks the remote's row as selected: mint outline on a lighter fill.
            setBackground(states(box(ROW_FOCUS,ACCENT),box(ROW_FOCUS,ACCENT),new ColorDrawable(0)));
            image=new ImageView(Shelf.this);
            image.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
            image.setBackgroundColor(0xff24362d);
            addView(image, dp(television?128:96), dp(television?72:54));
            LinearLayout labels=new LinearLayout(Shelf.this); labels.setOrientation(VERTICAL);
            labels.setPadding(dp(16),0,0,0); addView(labels,new LayoutParams(0,-2,1));
            title=label("",television?19:17,TEXT); title.setMaxLines(2); title.setEllipsize(TextUtils.TruncateAt.END);
            detail=label("",14,MUTED); labels.addView(title); labels.addView(detail);
        }
    }
    class Rows extends BaseAdapter {
        public int getCount(){return visible.size();} public Item getItem(int i){return visible.get(i);}
        public long getItemId(int i){return i;}
        public View getView(int i,View view,ViewGroup parent){
            MediaRow row=view==null?new MediaRow():(MediaRow)view;
            Item e=getItem(i);
            row.title.setText(e.title());
            JSONObject m=e.meta();
            String date=android.text.format.DateFormat.getMediumDateFormat(Shelf.this).format(new Date(e.date));
            String rating=m!=null&&m.optDouble("rating",0)>0?String.format(Locale.US,"★ %.1f   ·   ",m.optDouble("rating")):"";
            String length=e.length(false);
            row.detail.setText(rating+(length.isEmpty()?"":length+"   ·   ")+(e.folder?"Folder  ›":size(e))+"   ·   "+date);
            // Phones have no separate detail pane. Keep the episode text with its row.
            if(!television&&m!=null&&m.has("episodeCode")&&!m.optString("overview").isEmpty())
                row.detail.append("\n"+m.optString("overview"));
            thumbnails.bind(row.image,e,false);
            return row;
        }
    }
    public void onBackPressed(){int slash=path.lastIndexOf('/');if(slash>=0)go(path.substring(0,slash));else super.onBackPressed();}
    protected void onSaveInstanceState(Bundle b){super.onSaveInstanceState(b);b.putString("path",path);b.putString("query",filter.getText().toString());}
    protected void onDestroy(){generation++;io.shutdownNow();thumbnails.close();super.onDestroy();}
}
