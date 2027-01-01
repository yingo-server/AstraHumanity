package com.astra.humanity.lite;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

public class MainActivity extends Activity {
    private static final String PREFS = "astra_manager";
    private static final String KEY_URL = "server_url";

    private EditText urlInput;

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(24), dp(28), dp(24), dp(24));
        root.setBackgroundColor(Color.WHITE);
        scroll.addView(root);

        TextView title = new TextView(this);
        title.setText("AstraHumanity Lite");
        title.setTextSize(24f);
        title.setTextColor(Color.rgb(17, 24, 39));
        root.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("无 WebView 轻量版：仅保存服务端地址，并通过系统浏览器打开管理页面。");
        subtitle.setTextSize(14f);
        subtitle.setTextColor(Color.rgb(75, 85, 99));
        subtitle.setPadding(0, dp(8), 0, dp(20));
        root.addView(subtitle);

        TextView label = new TextView(this);
        label.setText("服务端地址（手动填写）");
        label.setTextSize(14f);
        label.setTextColor(Color.rgb(55, 65, 81));
        root.addView(label);

        SharedPreferences prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        urlInput = new EditText(this);
        urlInput.setHint("https://your-server:3005");
        urlInput.setSingleLine(true);
        urlInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        urlInput.setText(prefs.getString(KEY_URL, ""));
        urlInput.setSelectAllOnFocus(true);
        LinearLayout.LayoutParams inputParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        inputParams.topMargin = dp(6);
        root.addView(urlInput, inputParams);

        Button saveButton = new Button(this);
        saveButton.setText("保存地址");
        saveButton.setAllCaps(false);
        saveButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String url = normalizeUrl(urlInput.getText().toString());
                if (url == null) {
                    toast("请填写有效的 http:// 或 https:// 地址");
                    return;
                }
                prefs.edit().putString(KEY_URL, url).apply();
                urlInput.setText(url);
                if (isCleartext(url)) {
                    toast("地址已保存（注意：http:// 为明文传输，仅建议在可信内网使用）");
                } else {
                    toast("地址已保存");
                }
            }
        });
        root.addView(saveButton, buttonParams());

        Button openButton = new Button(this);
        openButton.setText("在系统浏览器中打开");
        openButton.setAllCaps(false);
        openButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String url = normalizeUrl(urlInput.getText().toString());
                if (url == null) {
                    toast("请填写有效的 http:// 或 https:// 地址");
                    return;
                }
                prefs.edit().putString(KEY_URL, url).apply();
                urlInput.setText(url);
                try {
                    Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                    startActivity(intent);
                } catch (ActivityNotFoundException err) {
                    toast("未找到可用的系统浏览器");
                }
            }
        });
        root.addView(openButton, buttonParams());

        Button copyButton = new Button(this);
        copyButton.setText("复制地址");
        copyButton.setAllCaps(false);
        copyButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String url = normalizeUrl(urlInput.getText().toString());
                if (url == null) {
                    toast("请填写有效的 http:// 或 https:// 地址");
                    return;
                }
                ClipboardManager clipboard = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                if (clipboard != null) {
                    clipboard.setPrimaryClip(ClipData.newPlainText("AstraHumanity", url));
                    toast("地址已复制");
                }
            }
        });
        root.addView(copyButton, buttonParams());

        TextView footer = new TextView(this);
        footer.setText("本版本不包含 WebView，不内置网页资源；APK 体积和内存占用更低。需要离线内置管理界面请使用 WebView 版本。");
        footer.setTextSize(12f);
        footer.setTextColor(Color.rgb(107, 114, 128));
        footer.setPadding(0, dp(18), 0, 0);
        footer.setGravity(Gravity.START);
        root.addView(footer);

        setContentView(scroll);
    }

    private LinearLayout.LayoutParams buttonParams() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
        );
        params.topMargin = dp(12);
        return params;
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }

    private static boolean isCleartext(String url) {
        return url != null && url.toLowerCase(java.util.Locale.ROOT).startsWith("http://");
    }

    private static String normalizeUrl(String raw) {
        String text = raw == null ? "" : raw.trim();
        if (text.isEmpty()) {
            return null;
        }
        // 未填写 scheme 时默认补齐 https://，避免把登录凭据以明文发往远端。
        // 用户显式写 http:// 时保留（可能是可信内网），由调用方给出明文传输提示。
        String lower = text.toLowerCase(java.util.Locale.ROOT);
        if (!lower.startsWith("http://") && !lower.startsWith("https://")) {
            if (text.contains("://")) {
                return null;
            }
            text = "https://" + text;
        }
        Uri uri = Uri.parse(text);
        String scheme = uri.getScheme();
        if (scheme == null || (!scheme.equalsIgnoreCase("http") && !scheme.equalsIgnoreCase("https"))) {
            return null;
        }
        if (uri.getHost() == null || uri.getHost().trim().isEmpty()) {
            return null;
        }
        while (text.endsWith("/")) {
            text = text.substring(0, text.length() - 1);
        }
        return text;
    }
}
