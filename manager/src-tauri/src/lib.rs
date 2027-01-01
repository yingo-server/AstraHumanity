use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU16, Ordering};
use std::sync::Arc;
use std::time::Duration;

use axum::body::Body;
use axum::extract::ws::{Message as WsMessage, WebSocket, WebSocketUpgrade};
use axum::extract::{Request, State};
use axum::http::header::{CACHE_CONTROL, CONTENT_TYPE};
use axum::http::{HeaderMap, HeaderValue, Method, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{any, get, post};
use axum::{Json, Router};
use futures_util::{SinkExt, StreamExt};
use rust_embed::RustEmbed;
use serde::{Deserialize, Serialize};
use serde_json::json;
use tauri::Manager;
use tokio::net::TcpListener;
use tokio_tungstenite::tungstenite::Message as UpstreamWsMessage;

const SECURITY_HEADERS_CSP: &str = "default-src 'self'; img-src 'self' data: blob: https:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; connect-src 'self' http://127.0.0.1:* http://localhost:* ws://127.0.0.1:* ws://localhost:* https:; font-src 'self' data:; media-src 'self' blob: data:; frame-ancestors 'none'; base-uri 'self'; worker-src 'self' blob:";
const SETUP_PAGE: &str = include_str!("../setup.html");
const MANAGER_SCRIPT: &str = r#"<a href="/__manager/" title="连接设置" style="position:fixed;right:14px;bottom:14px;z-index:2147483647;width:44px;height:44px;border-radius:50%;background:#7c3aed;color:#fff;display:flex;align-items:center;justify-content:center;font-size:20px;text-decoration:none;box-shadow:0 4px 16px rgba(0,0,0,.3)">⚙</a>"#;

#[derive(RustEmbed)]
#[folder = "../../dashboard/dist"]
struct Assets;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct ManagerConfig {
    #[serde(default)]
    server_url: String,
}

#[derive(Debug, Deserialize)]
struct SaveConfigRequest {
    server_url: String,
}

struct AppState {
    config_path: PathBuf,
    upstream: tokio::sync::RwLock<Option<String>>,
    client: reqwest::Client,
    local_port: AtomicU16,
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            let config_dir = app
                .path()
                .app_config_dir()
                .expect("failed to resolve app config dir");
            let _ = std::fs::create_dir_all(&config_dir);
            let config_path = config_dir.join("manager.json");
            let initial_upstream = load_upstream(&config_path);

            let client = reqwest::Client::builder()
                .redirect(reqwest::redirect::Policy::none())
                .connect_timeout(Duration::from_secs(15))
                .build()
                .expect("failed to build HTTP client");

            let state = Arc::new(AppState {
                config_path,
                upstream: tokio::sync::RwLock::new(initial_upstream),
                client,
                local_port: AtomicU16::new(0),
            });

            tauri::async_runtime::spawn(async move {
                match start_manager_server(state).await {
                    Ok(port) => {
                        let target = format!("http://127.0.0.1:{port}/");
                        // The configured window may be created slightly after setup on mobile.
                        for _ in 0..30 {
                            if let Some(window) = handle.get_webview_window("main") {
                                if let Ok(url) = tauri::Url::parse(&target) {
                                    if window.navigate(url).is_err() {
                                        let _ = window
                                            .eval(format!("window.location.replace({:?})", target));
                                    }
                                }
                                break;
                            }
                            tokio::time::sleep(Duration::from_millis(100)).await;
                        }
                    }
                    Err(err) => {
                        eprintln!("failed to start AstraHumanity manager proxy: {err:#}");
                    }
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running AstraHumanity Manager");
}

fn load_upstream(config_path: &Path) -> Option<String> {
    let raw = std::fs::read_to_string(config_path).ok()?;
    let cfg: ManagerConfig = serde_json::from_str(&raw).ok()?;
    normalize_server_url(&cfg.server_url).ok()
}

fn save_upstream(config_path: &Path, url: &str) -> std::io::Result<()> {
    let cfg = ManagerConfig {
        server_url: url.to_string(),
    };
    let body = serde_json::to_string_pretty(&cfg).unwrap_or_else(|_| "{}".to_string());
    let tmp_path = config_path.with_extension("json.tmp");
    #[cfg(unix)]
    {
        use std::io::Write;
        use std::os::unix::fs::OpenOptionsExt;
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&tmp_path)?;
        file.write_all(body.as_bytes())?;
        file.sync_all().ok();
    }
    #[cfg(not(unix))]
    {
        std::fs::write(&tmp_path, body)?;
    }
    std::fs::rename(tmp_path, config_path)
}

fn normalize_server_url(raw: &str) -> Result<String, String> {
    let mut text = raw.trim().to_string();
    if text.is_empty() {
        return Err("请填写服务端地址".to_string());
    }
    // 未填写 scheme 时默认补齐 https://，避免把登录凭据以明文发往远端。
    // 用户显式写 http:// 时保留（可能是可信内网），仅在界面示例与提示中给出说明。
    let lower = text.to_ascii_lowercase();
    if !lower.starts_with("http://") && !lower.starts_with("https://") {
        if text.contains("://") {
            return Err("服务端地址必须以 http:// 或 https:// 开头".to_string());
        }
        text = format!("https://{text}");
    }
    let parsed = url::Url::parse(&text).map_err(|_| "服务端地址格式不正确".to_string())?;
    if parsed.scheme() != "http" && parsed.scheme() != "https" {
        return Err("服务端地址必须以 http:// 或 https:// 开头".to_string());
    }
    if parsed.host_str().is_none() {
        return Err("服务端地址缺少主机名".to_string());
    }
    Ok(parsed.as_str().trim_end_matches('/').to_string())
}

async fn start_manager_server(state: Arc<AppState>) -> anyhow::Result<u16> {
    let app = Router::new()
        .route("/__manager", get(manager_page))
        .route("/__manager/", get(manager_page))
        .route("/__manager/config", post(save_config))
        .route("/api/v1/live-chat/ws", get(ws_proxy))
        .route("/api/v1/unified-chat/ws", get(ws_proxy))
        .route("/api/v1/chat/ws", get(ws_proxy))
        .route("/api/live_chat/ws", get(ws_proxy))
        .route("/api/unified_chat/ws", get(ws_proxy))
        .route("/api", any(http_proxy))
        .route("/api/*rest", any(http_proxy))
        .fallback(serve_static)
        .with_state(state.clone())
        .layer(middleware::from_fn_with_state(
            state.clone(),
            validate_local_request,
        ));

    for port in 18845u16..=18945u16 {
        match TcpListener::bind(("127.0.0.1", port)).await {
            Ok(listener) => {
                state.local_port.store(port, Ordering::SeqCst);
                tokio::spawn(async move {
                    let _ = axum::serve(listener, app).await;
                });
                return Ok(port);
            }
            Err(_) => continue,
        }
    }
    anyhow::bail!("no free localhost port available")
}

fn header_is_local_host(value: &str, port: u16) -> bool {
    let host = value.trim().to_ascii_lowercase();
    let port = port.to_string();
    host == format!("127.0.0.1:{port}")
        || host == format!("localhost:{port}")
        || host == format!("[::1]:{port}")
}

fn origin_is_local(value: &str, port: u16) -> bool {
    let origin = value.trim().to_ascii_lowercase();
    let port = port.to_string();
    origin == format!("http://127.0.0.1:{port}")
        || origin == format!("http://localhost:{port}")
        || origin == format!("http://[::1]:{port}")
}

async fn validate_local_request(
    State(state): State<Arc<AppState>>,
    req: Request,
    next: Next,
) -> Response {
    let port = state.local_port.load(Ordering::SeqCst);
    let host_ok = req
        .headers()
        .get("host")
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| header_is_local_host(value, port))
        || req
            .uri()
            .authority()
            .is_some_and(|authority| header_is_local_host(authority.as_str(), port));
    if !host_ok {
        return (
            StatusCode::FORBIDDEN,
            Json(json!({"status": "error", "message": "Forbidden host"})),
        )
            .into_response();
    }
    let origin = req
        .headers()
        .get("origin")
        .and_then(|value| value.to_str().ok())
        .map(str::to_string);
    let is_mutation = !matches!(*req.method(), Method::GET | Method::HEAD | Method::OPTIONS);
    if is_mutation {
        if !origin
            .as_deref()
            .is_some_and(|value| origin_is_local(value, port))
        {
            return (
                StatusCode::FORBIDDEN,
                Json(json!({"status": "error", "message": "Forbidden origin"})),
            )
                .into_response();
        }
    } else if let Some(origin) = origin.as_deref() {
        if !origin_is_local(origin, port) {
            return (
                StatusCode::FORBIDDEN,
                Json(json!({"status": "error", "message": "Forbidden origin"})),
            )
                .into_response();
        }
    }
    next.run(req).await
}

fn html_response(html: String) -> Response {
    let mut resp = Response::new(Body::from(html));
    resp.headers_mut().insert(
        CONTENT_TYPE,
        HeaderValue::from_static("text/html; charset=utf-8"),
    );
    resp.headers_mut()
        .insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    resp.headers_mut().insert(
        "content-security-policy",
        HeaderValue::from_static(SECURITY_HEADERS_CSP),
    );
    resp.headers_mut().insert(
        "x-content-type-options",
        HeaderValue::from_static("nosniff"),
    );
    resp
}

async fn manager_page(State(state): State<Arc<AppState>>) -> Response {
    let current = state.upstream.read().await.clone().unwrap_or_default();
    let literal = serde_json::to_string(&current).unwrap_or_else(|_| "\"\"".to_string());
    html_response(SETUP_PAGE.replace("__CURRENT_URL__", &literal))
}

async fn save_config(
    State(state): State<Arc<AppState>>,
    Json(payload): Json<SaveConfigRequest>,
) -> Response {
    match normalize_server_url(&payload.server_url) {
        Ok(url) => {
            if let Err(err) = save_upstream(&state.config_path, &url) {
                return (
                    StatusCode::INTERNAL_SERVER_ERROR,
                    Json(json!({"ok": false, "error": format!("保存配置失败: {err}")})),
                )
                    .into_response();
            }
            *state.upstream.write().await = Some(url);
            (StatusCode::OK, Json(json!({"ok": true}))).into_response()
        }
        Err(message) => (
            StatusCode::BAD_REQUEST,
            Json(json!({"ok": false, "error": message})),
        )
            .into_response(),
    }
}

fn is_hop_by_hop(name: &str) -> bool {
    matches!(
        name,
        "connection"
            | "keep-alive"
            | "proxy-authenticate"
            | "proxy-authorization"
            | "proxy-connection"
            | "te"
            | "trailer"
            | "transfer-encoding"
            | "upgrade"
    )
}

async fn http_proxy(State(state): State<Arc<AppState>>, req: Request) -> Response {
    let upstream = match state.upstream.read().await.clone() {
        Some(url) => url,
        None => {
            return (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(json!({"status": "error", "message": "尚未配置 AstrBot 服务端地址"})),
            )
                .into_response()
        }
    };

    let method = req.method().clone();
    let path_and_query = req
        .uri()
        .path_and_query()
        .map(|value| value.as_str().to_string())
        .unwrap_or_else(|| "/".to_string());
    let target = format!("{}{}", upstream.trim_end_matches('/'), path_and_query);

    let incoming_headers = req.headers().clone();
    let mut headers = HeaderMap::new();
    for (name, value) in incoming_headers.iter() {
        let lower = name.as_str().to_ascii_lowercase();
        if lower == "host" || lower == "content-length" || lower == "accept-encoding" {
            continue;
        }
        if is_hop_by_hop(&lower) {
            continue;
        }
        headers.append(name.clone(), value.clone());
    }

    let body = req.into_body();
    let stream = body.into_data_stream();
    let request_body = reqwest::Body::wrap_stream(stream);

    let upstream_resp = match state
        .client
        .request(method, &target)
        .headers(headers)
        .body(request_body)
        .send()
        .await
    {
        Ok(resp) => resp,
        Err(err) => {
            return (
                StatusCode::BAD_GATEWAY,
                Json(json!({"status": "error", "message": format!("无法连接服务端: {err}")})),
            )
                .into_response();
        }
    };

    let status = upstream_resp.status();
    let mut response_headers = HeaderMap::new();
    for (name, value) in upstream_resp.headers().iter() {
        let lower = name.as_str().to_ascii_lowercase();
        if is_hop_by_hop(&lower) {
            continue;
        }
        response_headers.append(name.clone(), value.clone());
    }

    let response_stream = upstream_resp.bytes_stream();
    let mut response = Response::new(Body::from_stream(response_stream));
    *response.status_mut() = status;
    *response.headers_mut() = response_headers;
    response
}

fn to_upstream_ws_message(message: WsMessage) -> Option<UpstreamWsMessage> {
    match message {
        WsMessage::Text(text) => Some(UpstreamWsMessage::Text(text.into())),
        WsMessage::Binary(bytes) => Some(UpstreamWsMessage::Binary(bytes.into())),
        WsMessage::Ping(bytes) => Some(UpstreamWsMessage::Ping(bytes.into())),
        WsMessage::Pong(bytes) => Some(UpstreamWsMessage::Pong(bytes.into())),
        WsMessage::Close(_) => Some(UpstreamWsMessage::Close(None)),
    }
}

fn from_upstream_ws_message(message: UpstreamWsMessage) -> Option<WsMessage> {
    match message {
        UpstreamWsMessage::Text(text) => Some(WsMessage::Text(text.to_string())),
        UpstreamWsMessage::Binary(bytes) => Some(WsMessage::Binary(bytes.to_vec())),
        UpstreamWsMessage::Ping(bytes) => Some(WsMessage::Ping(bytes.to_vec())),
        UpstreamWsMessage::Pong(bytes) => Some(WsMessage::Pong(bytes.to_vec())),
        UpstreamWsMessage::Close(_) => Some(WsMessage::Close(None)),
        UpstreamWsMessage::Frame(_) => None,
    }
}

async fn proxy_websocket(client_socket: WebSocket, upstream_ws_url: String) -> anyhow::Result<()> {
    let (upstream_socket, _) = tokio_tungstenite::connect_async(upstream_ws_url).await?;
    let (mut upstream_sink, mut upstream_stream) = upstream_socket.split();
    let (mut client_sink, mut client_stream) = client_socket.split();

    let client_to_upstream = async {
        while let Some(message) = client_stream.next().await {
            let message = message?;
            let is_close = matches!(message, WsMessage::Close(_));
            if let Some(outgoing) = to_upstream_ws_message(message) {
                upstream_sink.send(outgoing).await?;
            }
            if is_close {
                break;
            }
        }
        Ok::<(), anyhow::Error>(())
    };

    let upstream_to_client = async {
        while let Some(message) = upstream_stream.next().await {
            let message = message?;
            let is_close = matches!(message, UpstreamWsMessage::Close(_));
            if let Some(outgoing) = from_upstream_ws_message(message) {
                client_sink.send(outgoing).await?;
            }
            if is_close {
                break;
            }
        }
        Ok::<(), anyhow::Error>(())
    };

    tokio::select! {
        result = client_to_upstream => result?,
        result = upstream_to_client => result?,
    }
    Ok(())
}

async fn ws_proxy(
    State(state): State<Arc<AppState>>,
    ws: WebSocketUpgrade,
    req: Request,
) -> Response {
    let upstream = match state.upstream.read().await.clone() {
        Some(url) => url,
        None => {
            return (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(json!({"status": "error", "message": "尚未配置 AstrBot 服务端地址"})),
            )
                .into_response()
        }
    };

    let ws_base = if let Some(rest) = upstream.strip_prefix("https://") {
        format!("wss://{rest}")
    } else if let Some(rest) = upstream.strip_prefix("http://") {
        format!("ws://{rest}")
    } else {
        upstream
    };
    let path_and_query = req
        .uri()
        .path_and_query()
        .map(|value| value.as_str().to_string())
        .unwrap_or_else(|| "/".to_string());
    let target = format!("{}{}", ws_base.trim_end_matches('/'), path_and_query);

    ws.on_upgrade(move |socket| async move {
        if let Err(err) = proxy_websocket(socket, target).await {
            eprintln!("websocket proxy error: {err:#}");
        }
    })
}

fn inject_manager_button(html: &[u8]) -> Vec<u8> {
    let text = String::from_utf8_lossy(html);
    if let Some(pos) = text.rfind("</body>") {
        let mut output = String::with_capacity(text.len() + MANAGER_SCRIPT.len());
        output.push_str(&text[..pos]);
        output.push_str(MANAGER_SCRIPT);
        output.push_str(&text[pos..]);
        output.into_bytes()
    } else {
        html.to_vec()
    }
}

async fn serve_static(req: Request) -> Response {
    let requested = req.uri().path().trim_start_matches('/');
    let mut path = if requested.is_empty() {
        "index.html".to_string()
    } else {
        requested.to_string()
    };

    let mut asset = Assets::get(&path);
    if asset.is_none() && !path.contains('.') {
        path = "index.html".to_string();
        asset = Assets::get(&path);
    }

    match asset {
        Some(file) => {
            let mime = mime_guess::from_path(&path)
                .first_or_octet_stream()
                .to_string();
            let bytes = if path == "index.html" {
                inject_manager_button(file.data.as_ref())
            } else {
                file.data.into_owned()
            };
            let mut response = Response::new(Body::from(bytes));
            if let Ok(value) = HeaderValue::from_str(&mime) {
                response.headers_mut().insert(CONTENT_TYPE, value);
            }
            response.headers_mut().insert(
                "content-security-policy",
                HeaderValue::from_static(SECURITY_HEADERS_CSP),
            );
            response.headers_mut().insert(
                "x-content-type-options",
                HeaderValue::from_static("nosniff"),
            );
            if path.starts_with("assets/") {
                response.headers_mut().insert(
                    CACHE_CONTROL,
                    HeaderValue::from_static("public, max-age=31536000, immutable"),
                );
            } else {
                response
                    .headers_mut()
                    .insert(CACHE_CONTROL, HeaderValue::from_static("no-cache"));
            }
            response
        }
        None => (StatusCode::NOT_FOUND, "Not Found").into_response(),
    }
}
