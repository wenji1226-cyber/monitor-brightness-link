package com.owen.monitorlink;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.Switch;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity implements SensorEventListener {

    private static final int BG = 0xFF0E1013;
    private static final int CARD = 0xFF1A1C1F;
    private static final int FG = 0xFFF2F4F7;
    private static final int SUB = 0xFF8B929C;
    private static final int ACCENT = 0xFF4C8DFF;
    private static final int OK = 0xFF3DD68C;
    private static final int BAD = 0xFFE5484D;

    private SharedPreferences sp;
    private SensorManager sm;
    private Sensor light;
    private final ExecutorService pool = Executors.newFixedThreadPool(4);
    private final Handler ui = new Handler(Looper.getMainLooper());

    private TextView tvLux, tvPct, tvHint, tvStatus, tvPc;
    private Switch swAuto;

    private float smoothed = -1f;
    private int lastSent = -1;
    private long lastSendAt = 0L;
    private int pcBrightness = -1;
    private boolean scanning = false;

    private String host() { return sp.getString("host", "192.168.3.3:8770"); }
    private float maxNits() { return sp.getFloat("maxnits", 350f); }
    private float gammaC() { return sp.getFloat("gamma", 1.7f); }
    private int floorPct() { return sp.getInt("floor", 6); }

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        sp = getSharedPreferences("monitorlink", MODE_PRIVATE);
        sm = (SensorManager) getSystemService(SENSOR_SERVICE);
        light = sm == null ? null : sm.getDefaultSensor(Sensor.TYPE_LIGHT);
        buildUi();
        setStatus(light == null ? "本机没有光传感器" : "准备就绪", light == null ? BAD : SUB);
        readPcState();
    }

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private TextView label(String s, int size, int color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextColor(color);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, size);
        t.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
        return t;
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);
        root.setPadding(dp(22), dp(30), dp(22), dp(22));

        tvLux = label("环境 — lux", 14, SUB);
        root.addView(tvLux);

        LinearLayout bigRow = new LinearLayout(this);
        bigRow.setOrientation(LinearLayout.HORIZONTAL);
        bigRow.setGravity(Gravity.BOTTOM);
        bigRow.setPadding(0, dp(6), 0, 0);

        tvPct = label("--", 78, FG);
        tvPct.setIncludeFontPadding(false);
        TextView pctSign = label("%", 22, SUB);
        LinearLayout.LayoutParams sglp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        sglp.leftMargin = dp(6);
        sglp.bottomMargin = dp(10);
        bigRow.addView(tvPct);
        bigRow.addView(pctSign, sglp);
        root.addView(bigRow);

        tvHint = label("建议亮度", 14, SUB);
        root.addView(tvHint);

        tvStatus = label("", 13, SUB);
        LinearLayout.LayoutParams stlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        stlp.topMargin = dp(14);
        root.addView(tvStatus, stlp);

        View spacer = new View(this);
        root.addView(spacer, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        swAuto = new Switch(this);
        swAuto.setText("自动同步到电脑");
        swAuto.setTextColor(FG);
        swAuto.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        swAuto.setChecked(sp.getBoolean("auto", false));
        swAuto.setPadding(0, dp(8), 0, dp(8));
        swAuto.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton v, boolean on) {
                sp.edit().putBoolean("auto", on).apply();
                if (on) {
                    if (lastPct > 0) send(lastPct, true);
                    readPcState();
                } else {
                    setStatus("已暂停自动同步", SUB);
                }
            }
        });
        root.addView(swAuto);

        Button apply = new Button(this);
        apply.setText("立即应用");
        apply.setAllCaps(false);
        apply.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
        apply.setTextColor(0xFFFFFFFF);
        GradientDrawable g = new GradientDrawable();
        g.setColor(ACCENT);
        g.setCornerRadius(dp(14));
        apply.setBackground(g);
        apply.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (lastPct > 0) send(lastPct, true);
                else setStatus("还没读到光线", BAD);
            }
        });
        LinearLayout.LayoutParams alp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(54));
        alp.bottomMargin = dp(12);
        root.addView(apply, alp);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);

        Button find = flatButton("查找电脑");
        find.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { scanNetwork(); }
        });
        Button cfg = flatButton("设置");
        cfg.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { openSettings(); }
        });
        LinearLayout.LayoutParams half = new LinearLayout.LayoutParams(0,
                dp(46), 1f);
        LinearLayout.LayoutParams half2 = new LinearLayout.LayoutParams(0,
                dp(46), 1f);
        half2.leftMargin = dp(10);
        row.addView(find, half);
        row.addView(cfg, half2);
        root.addView(row);

        tvPc = label("", 12, SUB);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        plp.topMargin = dp(12);
        tvPc.setText("电脑: " + host());
        root.addView(tvPc, plp);

        setContentView(root);
    }

    private Button flatButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setTextColor(FG);
        GradientDrawable g = new GradientDrawable();
        g.setColor(CARD);
        g.setCornerRadius(dp(12));
        g.setStroke(1, 0xFF2A2D31);
        b.setBackground(g);
        return b;
    }

    private int lastPct = -1;

    // 环境照度 -> 目标屏幕亮度(nits)。锚点综合 Zhou 2021、Yu 2020、ISO 9241-303 与 GB/T 43978-2024。
    static float targetNits(float lux) {
        float[] e = {5f, 50f, 100f, 300f, 500f, 1000f, 2000f};
        float[] l = {20f, 45f, 80f, 120f, 140f, 200f, 300f};
        if (lux <= e[0]) return l[0];
        if (lux >= e[e.length - 1]) return l[l.length - 1];
        for (int i = 0; i < e.length - 1; i++) {
            if (lux <= e[i + 1]) {
                double t = (Math.log(lux) - Math.log(e[i]))
                        / (Math.log(e[i + 1]) - Math.log(e[i]));
                return (float) (l[i] + t * (l[i + 1] - l[i]));
            }
        }
        return l[l.length - 1];
    }

    // nits -> 显示器百分比。背光百分比与输出亮度近似幂律，指数由面板决定(经验 1.6~1.9)。
    static int pctForNits(float nits, float maxNits, float gamma, int floor) {
        if (nits <= 0f) return floor;
        double r = Math.min(1.0, nits / Math.max(1f, maxNits));
        int v = (int) Math.round(100.0 * Math.pow(r, 1.0 / gamma));
        if (v < floor) v = floor;
        if (v > 100) v = 100;
        return v;
    }

    private void setStatus(String s, int color) {
        tvStatus.setText(s);
        tvStatus.setTextColor(color);
    }

    @Override
    public void onSensorChanged(SensorEvent e) {
        float lux = e.values[0];
        smoothed = smoothed < 0 ? lux : smoothed * 0.72f + lux * 0.28f;
        float nits = targetNits(smoothed);
        int pct = pctForNits(nits, maxNits(), gammaC(), floorPct());
        tvLux.setText(String.format("环境 %.0f lux", smoothed));
        tvPct.setText(String.valueOf(pct));
        tvHint.setText(String.format("目标 %.0f nits · 建议亮度", nits));
        lastPct = pct;
        if (swAuto != null && swAuto.isChecked()) {
            maybeSend(pct);
        }
    }

    @Override
    public void onAccuracyChanged(Sensor s, int a) { }

    private void maybeSend(int pct) {
        long now = System.currentTimeMillis();
        boolean bigEnough = lastSent < 0 || Math.abs(pct - lastSent) >= 2;
        boolean notTooSoon = now - lastSendAt > 1200L;
        if (bigEnough && notTooSoon) {
            send(pct, false);
        }
    }

    private void send(final int pct, final boolean manual) {
        lastSent = pct;
        lastSendAt = System.currentTimeMillis();
        final String url = "http://" + host() + "/set?v=" + pct;
        pool.execute(new Runnable() {
            public void run() {
                String err = null;
                try {
                    HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
                    c.setConnectTimeout(2500);
                    c.setReadTimeout(2500);
                    c.setRequestMethod("GET");
                    int code = c.getResponseCode();
                    if (code != 200) err = "HTTP " + code;
                    c.disconnect();
                } catch (Exception ex) {
                    err = ex.getClass().getSimpleName();
                }
                final String e2 = err;
                ui.post(new Runnable() {
                    public void run() {
                        if (e2 == null) {
                            setStatus("已同步 " + pct + "%  ·  " + host(), OK);
                            tvHint.setText("自动同步中");
                        } else {
                            setStatus("发送失败: " + e2 + " · 检查电脑端和 Wi-Fi", BAD);
                        }
                    }
                });
            }
        });
    }

    private void readPcState() {
        readPcState(true);
    }

    private void readPcState(final boolean autoRecover) {
        final String url = "http://" + host() + "/api/state";
        pool.execute(new Runnable() {
            public void run() {
                String body = null;
                try {
                    HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
                    c.setConnectTimeout(2500);
                    c.setReadTimeout(2500);
                    BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), "UTF-8"));
                    StringBuilder sb = new StringBuilder();
                    String line;
                    while ((line = r.readLine()) != null) sb.append(line);
                    r.close();
                    c.disconnect();
                    body = sb.toString();
                } catch (Exception ignored) { }
                if (body == null) {
                    ui.post(new Runnable() {
                        public void run() {
                            if (swAuto.isChecked() && lastPct > 0) {
                                setStatus("连不上 " + host() + "，正在自动查找…", BAD);
                            } else {
                                setStatus("连不上电脑，正在自动查找…", BAD);
                            }
                            if (autoRecover) scanNetwork();
                        }
                    });
                    return;
                }
                try {
                    JSONObject o = new JSONObject(body);
                    final int cur = o.optInt("brightness", -1);
                    final String mon = o.optString("monitor", "");
                    ui.post(new Runnable() {
                        public void run() {
                            pcBrightness = cur;
                            tvPc.setText("电脑: " + host() + "  ·  当前 " + cur + "%"
                                    + (mon.length() > 0 ? "  ·  " + mon : ""));
                            if (!swAuto.isChecked()) setStatus("电脑在线", OK);
                        }
                    });
                } catch (Exception ignored) { }
            }
        });
    }

    private String localPrefix() {
        try {
            Enumeration<NetworkInterface> ifs = NetworkInterface.getNetworkInterfaces();
            while (ifs != null && ifs.hasMoreElements()) {
                NetworkInterface nif = ifs.nextElement();
                if (!nif.isUp() || nif.isLoopback()) continue;
                String nm = nif.getName().toLowerCase();
                if (nm.startsWith("tun") || nm.startsWith("tap")) continue;
                Enumeration<InetAddress> as = nif.getInetAddresses();
                while (as.hasMoreElements()) {
                    InetAddress a = as.nextElement();
                    String ip = a.getHostAddress();
                    if (ip != null && ip.indexOf('.') > 0 && ip.startsWith("192.168.")) {
                        return ip.substring(0, ip.lastIndexOf('.') + 1);
                    }
                }
            }
        } catch (Exception ignored) { }
        return "192.168.3.";
    }

    private void scanNetwork() {
        if (scanning) return;
        scanning = true;
        setStatus("正在扫描局域网…", SUB);
        pool.execute(new Runnable() {
            public void run() {
                String prefix = localPrefix();
                final List<String> found = Collections.synchronizedList(new ArrayList<String>());
                List<Thread> ts = new ArrayList<Thread>();
                for (int i = 1; i <= 254; i++) {
                    final String ip = prefix + i;
                    Thread t = new Thread(new Runnable() {
                        public void run() {
                            try {
                                Socket s = new Socket();
                                s.connect(new java.net.InetSocketAddress(ip, 8770), 120);
                                s.close();
                                found.add(ip);
                            } catch (Exception ignored) { }
                        }
                    });
                    t.start();
                    ts.add(t);
                }
                for (Thread t : ts) {
                    try { t.join(400); } catch (Exception ignored) { }
                }
                final String hit = found.isEmpty() ? null : found.get(0);
                ui.post(new Runnable() {
                    public void run() {
                        scanning = false;
                        if (hit == null) {
                            setStatus("没找到电脑端，检查防火墙/服务是否在跑", BAD);
                        } else {
                            sp.edit().putString("host", hit + ":8770").apply();
                            tvPc.setText("电脑: " + host());
                            setStatus("已自动连上 " + hit, OK);
                            readPcState(false);
                            if (lastPct > 0 && swAuto.isChecked()) send(lastPct, true);
                        }
                    }
                });
            }
        });
    }

    private void openSettings() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(8), dp(20), 0);

        final EditText eHost = field(box, "电脑地址 (IP:端口)", host());
        final EditText eNits = field(box, "屏幕最高亮度 nits(面板参数)", String.valueOf((int) maxNits()));
        final EditText eGam = field(box, "亮度曲线指数(1.5-2.0)", String.valueOf(gammaC()));
        final EditText eFloor = field(box, "最低亮度 %", String.valueOf(floorPct()));

        new AlertDialog.Builder(this)
                .setTitle("设置")
                .setView(box)
                .setPositiveButton("保存", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        try {
                            String h = eHost.getText().toString().trim();
                            if (h.indexOf(':') < 0) h = h + ":8770";
                            float mnits = Float.parseFloat(eNits.getText().toString().trim());
                            float gm = Float.parseFloat(eGam.getText().toString().trim());
                            int fl = Integer.parseInt(eFloor.getText().toString().trim());
                            if (mnits < 100f) mnits = 100f;
                            if (gm < 1.2f) gm = 1.2f;
                            if (gm > 2.5f) gm = 2.5f;
                            sp.edit().putString("host", h).putFloat("maxnits", mnits)
                                    .putFloat("gamma", gm).putInt("floor", fl).apply();
                            tvPc.setText("电脑: " + host());
                            lastSent = -1;
                            readPcState();
                        } catch (Exception ignored) { }
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private EditText field(LinearLayout box, String hint, String value) {
        TextView t = label(hint, 12, SUB);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tlp.topMargin = dp(12);
        box.addView(t, tlp);

        EditText e = new EditText(this);
        e.setText(value);
        e.setTextColor(FG);
        e.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        e.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        box.addView(e, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return e;
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (sm != null && light != null) {
            sm.registerListener(this, light, SensorManager.SENSOR_DELAY_NORMAL);
        }
        readPcState();
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (sm != null) sm.unregisterListener(this);
    }
}
