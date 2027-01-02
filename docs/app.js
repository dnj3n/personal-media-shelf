/**
 * Media Shelf 前端核心：
 * - WebCrypto AES-256-GCM 解密 data.enc 与 sync.enc
 * - 日本/欧美双分类 + 置顶名单更新 + 按当天往后倒序分组
 * - GitHub Secret Gist 双向自动同步（已看 / 隐藏 / 自定义女优与博主名单）
 */

const LS_PASS = "ms_pass_v1";
const LS_STATE = "ms_state_v1";
const LS_PREFS = "ms_prefs_v1";
const GIST_FILENAME = "media_radar_state.json";

const WEST_STUDIO_QUICK = ["全部厂牌", "Vixen", "Blacked", "Deeper", "Tushy", "Slayed", "Nubile Films", "Bellesa", "SexArt", "个人向"];
const CN_CAT_QUICK = ["全部国产", "探花", "网黄", "大瓜", "传媒精品"];
const OF_CAT_QUICK = ["全部OF·微密", "微密/维密", "华语OF", "欧美OF", "维密内衣"];
const PAGE_BATCH_SIZE = 60;

// 51CG 超清图床 AES-128-CBC 浏览器端实时解密器 + Fapix 同源加密分片秒显器
const CG51_KEY_RAW = new TextEncoder().encode("f5d965df75336270");
const CG51_IV_RAW = new TextEncoder().encode("97b60394abc2fbe1");
let cg51CryptoKeyPromise = null;
const decryptedImgCache = new Map();
const thumbPackCache = new Map(); // packName -> Promise<Map<itemId, blobUrl>>
let activeSessionPassword = "";

async function loadThumbPack(packName) {
  if (!packName || !activeSessionPassword) return null;
  if (thumbPackCache.has(packName)) return thumbPackCache.get(packName);
  const task = (async () => {
    const res = await fetch(`./t/${packName}.enc?v=6`);
    if (!res.ok) throw new Error(`Pack ${packName} HTTP ${res.status}`);
    const encJson = await res.json();
    const mapObj = await decryptPayload(encJson, activeSessionPassword);
    const out = new Map();
    for (const [id, b64] of Object.entries(mapObj)) {
      const bytes = b64ToBytes(b64);
      const mime = bytes[0] === 0xff && bytes[1] === 0xd8 ? "image/jpeg" : "image/webp";
      out.set(id, URL.createObjectURL(new Blob([bytes], { type: mime })));
    }
    return out;
  })();
  thumbPackCache.set(packName, task);
  try {
    return await task;
  } catch (err) {
    thumbPackCache.delete(packName);
    return null;
  }
}

async function resolvePackedThumb(packName, itemId, fallbackUrl) {
  const map = await loadThumbPack(packName);
  if (map && map.has(itemId)) return map.get(itemId);
  return fallbackUrl;
}

function getCg51Key() {
  if (!cg51CryptoKeyPromise) {
    cg51CryptoKeyPromise = crypto.subtle.importKey("raw", CG51_KEY_RAW, { name: "AES-CBC" }, false, ["decrypt"]);
  }
  return cg51CryptoKeyPromise;
}

async function decrypt51cgImageToBlobUrl(url) {
  if (decryptedImgCache.has(url)) return decryptedImgCache.get(url);
  const task = (async () => {
    const res = await fetch(url, { mode: "cors", referrerPolicy: "no-referrer" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const buf = await res.arrayBuffer();
    const bytes = new Uint8Array(buf);
    // 若本身就是明文 JPEG/PNG/WebP 直接返回 Blob
    if (
      (bytes[0] === 0xff && bytes[1] === 0xd8) ||
      (bytes[0] === 0x89 && bytes[1] === 0x50) ||
      (bytes[0] === 0x52 && bytes[1] === 0x49)
    ) {
      return URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" }));
    }
    const key = await getCg51Key();
    const plain = await crypto.subtle.decrypt({ name: "AES-CBC", iv: CG51_IV_RAW }, key, buf);
    return URL.createObjectURL(new Blob([plain], { type: "image/jpeg" }));
  })();
  decryptedImgCache.set(url, task);
  try {
    return await task;
  } catch (err) {
    decryptedImgCache.delete(url);
    throw err;
  }
}

const cipherImgObserver =
  typeof IntersectionObserver !== "undefined"
    ? new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const img = entry.target;
            cipherImgObserver.unobserve(img);
            const packName = img.dataset.thumbPack;
            const packId = img.dataset.thumbId;
            if (packName && packId) {
              resolvePackedThumb(packName, packId, img.dataset.origUrl || "")
                .then((blobUrl) => {
                  if (blobUrl) {
                    img.src = blobUrl;
                    img.dataset.resolvedSrc = blobUrl;
                    img.style.opacity = "1";
                  }
                })
                .catch(() => {
                  if (img.dataset.origUrl) {
                    img.src = img.dataset.origUrl;
                    img.style.opacity = "1";
                  }
                });
              continue;
            }
            const encUrl = img.dataset.cipherUrl;
            if (!encUrl) continue;
            decrypt51cgImageToBlobUrl(encUrl)
              .then((blobUrl) => {
                img.src = blobUrl;
                img.dataset.resolvedSrc = blobUrl;
                img.style.opacity = "1";
              })
              .catch(() => {
                img.style.opacity = "0.25";
                img.src = "./icon.svg";
              });
          }
        },
        { rootMargin: "420px 0px" }
      )
    : null;

const appState = {
  data: null,
  syncCfg: null, // { gistId, token }
  userState: {
    version: 1,
    watched: [],
    hidden: [],
    custom_jp_add: [],
    custom_jp_remove: [],
    custom_west_add: [],
    custom_west_remove: [],
    custom_cn_add: [],
    custom_cn_remove: [],
    custom_of_add: [],
    custom_of_remove: [],
    updated_at: "",
  },
  region: "jp",
  mode: "all", // all | watchlist | curated
  hideWatched: true,
  search: "",
  studioFilter: "全部厂牌",
  cnCatFilter: "全部国产",
  ofCatFilter: "全部OF·微密",
  visibleLimit: PAGE_BATCH_SIZE,
  drawerTab: "jp",
  mobileTwoCol: false,
  syncTimer: null,
};

// ---------------- WebCrypto AES-256-GCM ----------------

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function decryptPayload(encJson, password) {
  const enc = new TextEncoder();
  const salt = b64ToBytes(encJson.salt);
  const iv = b64ToBytes(encJson.iv);
  const ct = b64ToBytes(encJson.ct);
  const iter = encJson.iter || 150000;

  const baseKey = await crypto.subtle.importKey(
    "raw",
    enc.encode(password),
    { name: "PBKDF2" },
    false,
    ["deriveKey"]
  );
  const aesKey = await crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations: iter, hash: "SHA-256" },
    baseKey,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );
  const plainBuf = await crypto.subtle.decrypt({ name: "AES-GCM", iv }, aesKey, ct);
  const text = new TextDecoder().decode(plainBuf);
  return JSON.parse(text);
}

// ---------------- 工具与持久化 ----------------

function loadLocalPrefs() {
  try {
    const p = JSON.parse(localStorage.getItem(LS_PREFS) || "{}");
    if (["jp", "west", "cn", "of"].includes(p.region)) appState.region = p.region;
    if (typeof p.hideWatched === "boolean") appState.hideWatched = p.hideWatched;
    if (typeof p.mobileTwoCol === "boolean") appState.mobileTwoCol = p.mobileTwoCol;
  } catch {}
  document.body.classList.toggle("mobile-two-col", appState.mobileTwoCol);
}

function saveLocalPrefs() {
  localStorage.setItem(
    LS_PREFS,
    JSON.stringify({
      region: appState.region,
      hideWatched: appState.hideWatched,
      mobileTwoCol: appState.mobileTwoCol,
    })
  );
}

function loadLocalUserState() {
  try {
    const s = JSON.parse(localStorage.getItem(LS_STATE) || "null");
    if (s && typeof s === "object") {
      appState.userState = { ...appState.userState, ...s };
    }
  } catch {}
}

function saveLocalUserState() {
  appState.userState.updated_at = new Date().toISOString();
  localStorage.setItem(LS_STATE, JSON.stringify(appState.userState));
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => {
    el.hidden = true;
  }, 2200);
}

function setSyncUI(status, text) {
  const dot = document.getElementById("sync-dot");
  dot.className = `sync-dot ${status}`;
  dot.title = text;
  const label = document.getElementById("sync-status-text");
  if (label) label.textContent = text;
}

// ---------------- Secret Gist 双向同步 ----------------

function mergeStates(localSt, remoteSt) {
  if (!remoteSt) return localSt;
  const uniq = (a = [], b = []) => Array.from(new Set([...a, ...b]));
  // 以较新的 updated_at 为增删名单主导，watched/hidden 做并集避免多端丢失
  const remoteNewer = (remoteSt.updated_at || "") >= (localSt.updated_at || "");
  const primary = remoteNewer ? remoteSt : localSt;
  return {
    version: 1,
    watched: uniq(localSt.watched, remoteSt.watched),
    hidden: uniq(localSt.hidden, remoteSt.hidden),
    custom_jp_add: primary.custom_jp_add || [],
    custom_jp_remove: primary.custom_jp_remove || [],
    custom_west_add: primary.custom_west_add || [],
    custom_west_remove: primary.custom_west_remove || [],
    custom_cn_add: primary.custom_cn_add || [],
    custom_cn_remove: primary.custom_cn_remove || [],
    custom_of_add: primary.custom_of_add || [],
    custom_of_remove: primary.custom_of_remove || [],
    updated_at: primary.updated_at || new Date().toISOString(),
  };
}

async function pullGistState() {
  if (!appState.syncCfg?.gistId || !appState.syncCfg?.token) {
    setSyncUI("", "仅本机保存（未启用云端同步）");
    return;
  }
  setSyncUI("syncing", "正在从云端同步...");
  try {
    const res = await fetch(`https://api.github.com/gists/${appState.syncCfg.gistId}?t=${Date.now()}`, {
      headers: {
        Authorization: `Bearer ${appState.syncCfg.token}`,
        Accept: "application/vnd.github+json",
      },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const gist = await res.json();
    const content = gist.files?.[GIST_FILENAME]?.content;
    if (content) {
      const remote = JSON.parse(content);
      appState.userState = mergeStates(appState.userState, remote);
      localStorage.setItem(LS_STATE, JSON.stringify(appState.userState));
      renderAll();
    }
    setSyncUI("ok", "云端已同步 ✓");
  } catch (err) {
    console.warn("Gist pull failed:", err);
    setSyncUI("err", "云端同步失败（将暂存本机）");
  }
}

function schedulePushGist() {
  saveLocalUserState();
  if (!appState.syncCfg?.gistId || !appState.syncCfg?.token) return;
  setSyncUI("syncing", "正在同步到云端...");
  clearTimeout(appState.syncTimer);
  appState.syncTimer = setTimeout(pushGistStateNow, 900);
}

async function pushGistStateNow() {
  if (!appState.syncCfg?.gistId || !appState.syncCfg?.token) return;
  try {
    const res = await fetch(`https://api.github.com/gists/${appState.syncCfg.gistId}`, {
      method: "PATCH",
      headers: {
        Authorization: `Bearer ${appState.syncCfg.token}`,
        Accept: "application/vnd.github+json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        files: {
          [GIST_FILENAME]: {
            content: JSON.stringify(appState.userState, null, 2),
          },
        },
      }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    setSyncUI("ok", "云端已同步 ✓");
  } catch (err) {
    console.warn("Gist push failed:", err);
    setSyncUI("err", "同步失败，稍后重试");
  }
}

// ---------------- 名单计算与动态匹配 ----------------

function getRegionKeys(region) {
  if (region === "jp") return { add: "custom_jp_add", rem: "custom_jp_remove", label: "日本", defKey: "jp_actresses" };
  if (region === "west") return { add: "custom_west_add", rem: "custom_west_remove", label: "欧美", defKey: "west_watchlist" };
  if (region === "cn") return { add: "custom_cn_add", rem: "custom_cn_remove", label: "国产", defKey: "cn_watchlist" };
  return { add: "custom_of_add", rem: "custom_of_remove", label: "OF·微密", defKey: "of_watchlist" };
}

function getEffectiveWatchlist(region) {
  const keys = getRegionKeys(region);
  const defaults = appState.data?.defaults?.[keys.defKey] || [];
  const added = appState.userState[keys.add] || [];
  const removed = new Set((appState.userState[keys.rem] || []).map((x) => x.toLowerCase()));
  const out = [];
  const seen = new Set();
  for (const name of [...added, ...defaults]) {
    const low = name.trim().toLowerCase();
    if (!low || removed.has(low) || seen.has(low)) continue;
    seen.add(low);
    out.push(name.trim());
  }
  return out;
}

function isItemInWatchlist(item) {
  const keys = getRegionKeys(item.region);
  const removed = new Set((appState.userState[keys.rem] || []).map((x) => x.toLowerCase()));
  const added = (appState.userState[keys.add] || []).map((x) => x.toLowerCase());

  const blob = `${item.title} ${(item.actors || []).join(" ")}`.toLowerCase();
  if (added.some((name) => name && blob.includes(name))) return true;

  if (item.is_watchlist) {
    if ((item.actors || []).length > 0 && item.actors.every((a) => removed.has(a.toLowerCase()))) {
      return false;
    }
    return true;
  }
  return false;
}

function addNameToWatchlist(region, rawName) {
  const name = rawName.trim();
  if (!name) return;
  const keys = getRegionKeys(region);
  appState.userState[keys.rem] = (appState.userState[keys.rem] || []).filter((x) => x.toLowerCase() !== name.toLowerCase());
  if (!(appState.userState[keys.add] || []).some((x) => x.toLowerCase() === name.toLowerCase())) {
    appState.userState[keys.add] = [name, ...(appState.userState[keys.add] || [])];
  }
  schedulePushGist();
  renderAll();
  renderDrawerList();
  showToast(`已加入${keys.label}名单：${name}`);
}

function removeNameFromWatchlist(region, rawName) {
  const name = rawName.trim();
  const keys = getRegionKeys(region);
  appState.userState[keys.add] = (appState.userState[keys.add] || []).filter((x) => x.toLowerCase() !== name.toLowerCase());
  if (!(appState.userState[keys.rem] || []).some((x) => x.toLowerCase() === name.toLowerCase())) {
    appState.userState[keys.rem] = [...(appState.userState[keys.rem] || []), name];
  }
  schedulePushGist();
  renderAll();
  renderDrawerList();
  showToast(`已移除：${name}`);
}

// ---------------- 渲染逻辑 ----------------

function formatDateLabel(dateStr, todayStr) {
  if (!dateStr) return "近期更新";
  if (dateStr === todayStr) return `今天 · ${dateStr}`;
  const t = new Date(`${todayStr}T00:00:00+08:00`);
  const d = new Date(`${dateStr}T00:00:00+08:00`);
  const diff = Math.round((t - d) / 86400000);
  if (diff === 1) return `昨天 · ${dateStr}`;
  if (diff === 2) return `前天 · ${dateStr}`;
  return dateStr;
}

function escapeHtml(s) {
  return String(s || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

// ---------------- 单活预览控制器（支持 MP4 视频预览 + 多帧轮播预览） ----------------

let activePreviewStopper = null;

function stopActivePreview() {
  if (activePreviewStopper) {
    const fn = activePreviewStopper;
    activePreviewStopper = null;
    fn();
  }
}

function resolveHdCover(item) {
  let cover = item.cover || "";
  let fallback = item.cover_fallback || "";
  // 兼容旧缓存中 Jable 的 320x180 小图，自动升级为高清 preview.jpg
  if (/jable\.tv\/.+\/\d+x\d+\/\d+\.jpg$/i.test(cover)) {
    fallback = fallback || cover;
    cover = cover.replace(/\/\d+x\d+\/\d+\.jpg$/i, "/preview.jpg");
  }
  return { cover, fallback };
}

function startCardPreview(thumbWrap, imgEl, btnEl, item, originalCover) {
  const isThisPlaying = btnEl.classList.contains("playing");
  stopActivePreview();
  if (isThisPlaying) return;

  const videoUrl = item.preview_video || "";
  const frames = Array.isArray(item.preview_frames) ? item.preview_frames.filter(Boolean) : [];
  if (!videoUrl && frames.length === 0) return;

  btnEl.classList.add("playing");

  if (videoUrl) {
    btnEl.textContent = "加载中…";
    const video = document.createElement("video");
    video.className = "preview-video";
    video.src = videoUrl;
    video.muted = true;
    video.loop = true;
    video.autoplay = true;
    video.playsInline = true;
    video.setAttribute("muted", "");
    video.setAttribute("playsinline", "");
    video.setAttribute("webkit-playsinline", "");
    video.preload = "auto";
    video.referrerPolicy = "no-referrer";

    let stopped = false;
    const stop = () => {
      if (stopped) return;
      stopped = true;
      try {
        video.pause();
        video.removeAttribute("src");
        video.load();
      } catch {}
      video.remove();
      btnEl.classList.remove("playing");
      btnEl.textContent = "▶ 预览";
    };

    video.addEventListener("playing", () => {
      if (!stopped) btnEl.textContent = "■ 停止";
    });
    video.addEventListener("error", () => {
      if (!stopped) {
        stop();
        showToast("该片预览流暂不可用，请点封面直达播放");
      }
    });

    thumbWrap.appendChild(video);
    video.play().catch(() => {});
    activePreviewStopper = stop;
    return;
  }

  // 多帧轮播模式（Eporner 全片关键帧）
  btnEl.textContent = "■ 停止";
  const prog = document.createElement("div");
  prog.className = "preview-progress";
  const bar = document.createElement("div");
  bar.className = "preview-progress-bar";
  prog.appendChild(bar);
  thumbWrap.appendChild(prog);

  // 预加载关键帧，确保切换丝滑无闪烁
  frames.forEach((src) => {
    const pre = new Image();
    pre.referrerPolicy = "no-referrer";
    pre.src = src;
  });

  let idx = 0;
  const showFrame = () => {
    imgEl.src = frames[idx];
    bar.style.width = `${Math.round(((idx + 1) / frames.length) * 100)}%`;
    idx = (idx + 1) % frames.length;
  };
  showFrame();
  const timer = setInterval(showFrame, 680);

  activePreviewStopper = () => {
    clearInterval(timer);
    prog.remove();
    imgEl.src = originalCover;
    btnEl.classList.remove("playing");
    btnEl.textContent = "▶ 预览";
  };
}

function openLightbox(imgUrl, title, playUrl) {
  document.getElementById("lightbox-img").src = imgUrl;
  document.getElementById("lightbox-title").textContent = title;
  document.getElementById("lightbox-go").href = playUrl;
  document.getElementById("lightbox").hidden = false;
}

function closeLightbox() {
  document.getElementById("lightbox").hidden = true;
  document.getElementById("lightbox-img").src = "";
}

function buildCardEl(item) {
  const watchedSet = new Set(appState.userState.watched);
  const isWatched = watchedSet.has(item.id);
  const isWatchlist = isItemInWatchlist(item);
  const effWatchSet = new Set(getEffectiveWatchlist(item.region).map((x) => x.toLowerCase()));

  const { cover: hdCover, fallback: coverFallback } = resolveHdCover(item);
  const hasPreview = Boolean(item.preview_video || (item.preview_frames && item.preview_frames.length > 0));

  const card = document.createElement("article");
  card.className = `card${isWatchlist ? " is-watchlist" : ""}${isWatched ? " is-watched" : ""}`;

  const topLeftBadges = [];
  if (isWatchlist) {
    topLeftBadges.push(`<span class="pill pill-gold">♥ 心头好</span>`);
  }
  if (item.studio) {
    topLeftBadges.push(`<span class="pill pill-studio">${escapeHtml(item.studio)}</span>`);
  } else if (!isWatchlist && item.reason) {
    topLeftBadges.push(`<span class="pill pill-studio">${escapeHtml(item.reason)}</span>`);
  }
  topLeftBadges.push(`<span class="badge-source-top">${escapeHtml(item.source)}</span>`);

  const actorsHtml = (item.actors || [])
    .slice(0, 2)
    .map((actor) => {
      const inList = effWatchSet.has(actor.toLowerCase());
      const followTag = inList
        ? ""
        : `<button class="actor-chip follow-btn" data-follow="${escapeHtml(actor)}" title="加入关注名单">+ 关注</button>`;
      return `<button class="actor-chip" data-filter-actor="${escapeHtml(actor)}" title="按 ${escapeHtml(actor)} 筛选">${escapeHtml(actor)}</button>${followTag}`;
    })
    .join("");

  const codeHtml = item.code ? `<span class="card-code">${escapeHtml(item.code)}</span>` : "";

  const isCipher51 = item.cover_cipher === "51cg";
  const hasPack = Boolean(item.cover_pack && activeSessionPassword);
  const initialImgSrc = isCipher51 || hasPack ? "./icon.svg" : hdCover;

  card.innerHTML = `
    <a class="card-link" href="${escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer">
      <div class="thumb-wrap">
        <img class="thumb-img" src="${escapeHtml(initialImgSrc)}" alt="${escapeHtml(item.title)}" loading="lazy" referrerpolicy="no-referrer"${isCipher51 || hasPack ? ' style="opacity:0.2"' : ""}>
        <div class="badge-tl">${topLeftBadges.join("")}</div>
        ${item.quality ? `<span class="badge-tr">${escapeHtml(item.quality)}</span>` : ""}
        ${hasPreview ? `<button type="button" class="preview-btn" title="原地动态预览">▶ 预览</button>` : `<button type="button" class="preview-btn zoom-btn" title="查看高清大图">🔍 大图</button>`}
        ${item.duration ? `<span class="badge-br">${escapeHtml(item.duration)}</span>` : ""}
      </div>
      <div class="card-body">
        <h3 class="card-title">${codeHtml}${escapeHtml(item.title)}</h3>
      </div>
    </a>
    <div class="card-footer">
      <div class="actors-row">${actorsHtml}</div>
      <div class="card-actions">
        <button class="act-btn watch-btn${isWatched ? " active" : ""}" data-id="${escapeHtml(item.id)}">${isWatched ? "✓ 已看" : "已看"}</button>
        <button class="act-btn hide-btn" data-hide="${escapeHtml(item.id)}" title="不再显示">×</button>
      </div>
    </div>
  `;

  // 封面高清加载：Fapix 同源加密分片 / 51CG 实时解密 / 常规直连自动回退
  const img = card.querySelector(".thumb-img");
  let usedFallback = false;
  if (hasPack) {
    img.dataset.thumbPack = item.cover_pack;
    img.dataset.thumbId = item.id;
    img.dataset.origUrl = hdCover;
    if (cipherImgObserver) {
      cipherImgObserver.observe(img);
    } else {
      resolvePackedThumb(item.cover_pack, item.id, hdCover).then((u) => {
        img.src = u;
        img.dataset.resolvedSrc = u;
        img.style.opacity = "1";
      });
    }
  } else if (isCipher51) {
    img.dataset.cipherUrl = hdCover;
    if (cipherImgObserver) {
      cipherImgObserver.observe(img);
    } else {
      decrypt51cgImageToBlobUrl(hdCover)
        .then((u) => {
          img.src = u;
          img.dataset.resolvedSrc = u;
          img.style.opacity = "1";
        })
        .catch(() => {});
    }
  } else {
    img.addEventListener("error", () => {
      if (!usedFallback && coverFallback && img.src !== coverFallback) {
        usedFallback = true;
        img.src = coverFallback;
        return;
      }
      img.style.opacity = "0.25";
      img.src = "./icon.svg";
    });
  }

  // 预览按钮（MP4/多帧原地预览；无视频流时点开高清大图弹层）
  const thumbWrap = card.querySelector(".thumb-wrap");
  const previewBtn = card.querySelector(".preview-btn");
  if (previewBtn && hasPreview) {
    previewBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      startCardPreview(thumbWrap, img, previewBtn, item, usedFallback ? coverFallback : hdCover);
    });

    // 桌面端鼠标悬停 450ms 自动预览，移走停止（触屏设备不触发）
    if (window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
      let hoverTimer = null;
      thumbWrap.addEventListener("mouseenter", () => {
        hoverTimer = setTimeout(() => {
          if (!previewBtn.classList.contains("playing")) {
            startCardPreview(thumbWrap, img, previewBtn, item, usedFallback ? coverFallback : hdCover);
          }
        }, 450);
      });
      thumbWrap.addEventListener("mouseleave", () => {
        clearTimeout(hoverTimer);
        if (previewBtn.classList.contains("playing")) {
          stopActivePreview();
        }
      });
    }
  } else if (previewBtn && !hasPreview) {
    previewBtn.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (isCipher51) {
        try {
          const resolved = img.dataset.resolvedSrc || (await decrypt51cgImageToBlobUrl(hdCover));
          openLightbox(resolved, item.title, item.url);
        } catch {
          showToast("封面加载失败，直接前往原站查看");
        }
      } else {
        openLightbox(usedFallback ? coverFallback : hdCover, item.title, item.url);
      }
    });
  }

  // 事件绑定
  card.querySelector(".watch-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    const id = item.id;
    const idx = appState.userState.watched.indexOf(id);
    if (idx >= 0) {
      appState.userState.watched.splice(idx, 1);
      showToast("已取消已看");
    } else {
      appState.userState.watched.push(id);
      showToast("已标记为看过");
    }
    schedulePushGist();
    renderAll();
  });

  card.querySelector(".hide-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    if (!appState.userState.hidden.includes(item.id)) {
      appState.userState.hidden.push(item.id);
    }
    schedulePushGist();
    renderAll();
    showToast("已隐藏该影片");
  });

  card.querySelectorAll("[data-filter-actor]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      appState.search = btn.dataset.filterActor;
      document.getElementById("search-input").value = appState.search;
      document.getElementById("btn-clear-search").hidden = false;
      renderAll();
    });
  });

  card.querySelectorAll("[data-follow]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      addNameToWatchlist(item.region, btn.dataset.follow);
    });
  });

  return card;
}

function getFilteredItems(region) {
  const raw = appState.data?.[region] || [];
  const watchedSet = new Set(appState.userState.watched);
  const hiddenSet = new Set(appState.userState.hidden);
  const q = appState.search.trim().toLowerCase();

  return raw.filter((item) => {
    if (hiddenSet.has(item.id)) return false;
    if (appState.hideWatched && watchedSet.has(item.id)) return false;

    const wl = isItemInWatchlist(item);
    if (appState.mode === "watchlist" && !wl) return false;
    if (appState.mode === "curated" && wl) return false;

    if (region === "west" && appState.studioFilter !== "全部厂牌") {
      if (appState.studioFilter === "个人向") {
        if (item.studio) return false;
      } else {
        const st = (item.studio || "").toLowerCase();
        if (!st.includes(appState.studioFilter.toLowerCase())) return false;
      }
    }

    if (region === "cn" && appState.cnCatFilter !== "全部国产") {
      if ((item.studio || "") !== appState.cnCatFilter) return false;
    }

    if (region === "of" && appState.ofCatFilter !== "全部OF·微密") {
      if ((item.studio || "") !== appState.ofCatFilter) return false;
    }

    if (q) {
      const hay = `${item.code || ""} ${item.title} ${(item.actors || []).join(" ")} ${item.studio || ""} ${item.source || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderStudioBar() {
  const bar = document.getElementById("studio-bar");
  if (appState.region === "west") {
    bar.hidden = false;
    bar.innerHTML = "";
    for (const label of WEST_STUDIO_QUICK) {
      const btn = document.createElement("button");
      btn.className = `studio-pill${appState.studioFilter === label ? " active" : ""}`;
      btn.textContent = label;
      btn.addEventListener("click", () => {
        appState.studioFilter = label;
        appState.visibleLimit = PAGE_BATCH_SIZE;
        renderAll();
      });
      bar.appendChild(btn);
    }
    return;
  }
  if (appState.region === "cn") {
    bar.hidden = false;
    bar.innerHTML = "";
    for (const label of CN_CAT_QUICK) {
      const btn = document.createElement("button");
      btn.className = `studio-pill${appState.cnCatFilter === label ? " active" : ""}`;
      btn.textContent = label;
      btn.addEventListener("click", () => {
        appState.cnCatFilter = label;
        appState.visibleLimit = PAGE_BATCH_SIZE;
        renderAll();
      });
      bar.appendChild(btn);
    }
    return;
  }
  if (appState.region === "of") {
    bar.hidden = false;
    bar.innerHTML = "";
    for (const label of OF_CAT_QUICK) {
      const btn = document.createElement("button");
      btn.className = `studio-pill${appState.ofCatFilter === label ? " active" : ""}`;
      btn.textContent = label;
      btn.addEventListener("click", () => {
        appState.ofCatFilter = label;
        appState.visibleLimit = PAGE_BATCH_SIZE;
        renderAll();
      });
      bar.appendChild(btn);
    }
    return;
  }
  bar.hidden = true;
}

function renderAll() {
  if (!appState.data) return;
  stopActivePreview();

  // 更新顶部 Tab 与未看计数
  const hiddenSet = new Set(appState.userState.hidden);
  const watchedSet = new Set(appState.userState.watched);
  const countUnwatched = (reg) =>
    (appState.data[reg] || []).filter((x) => !hiddenSet.has(x.id) && (!appState.hideWatched || !watchedSet.has(x.id))).length;

  document.getElementById("badge-jp").textContent = countUnwatched("jp");
  document.getElementById("badge-west").textContent = countUnwatched("west");
  document.getElementById("badge-cn").textContent = countUnwatched("cn");
  document.getElementById("badge-of").textContent = countUnwatched("of");

  document.querySelectorAll(".region-tab").forEach((el) => {
    el.classList.toggle("active", el.dataset.region === appState.region);
  });
  document.querySelectorAll(".filter-chips .chip[data-mode]").forEach((el) => {
    el.classList.toggle("active", el.dataset.mode === appState.mode);
  });
  document.getElementById("btn-hide-watched").classList.toggle("active", appState.hideWatched);

  renderStudioBar();

  const items = getFilteredItems(appState.region);
  const todayStr = appState.data.today || new Date().toISOString().slice(0, 10);

  // 元信息条
  const updatedTime = (appState.data.updated_at || "").replace("T", " ").slice(0, 16);
  document.getElementById("meta-strip").innerHTML = `
    <span>更新于 ${escapeHtml(updatedTime || "刚刚")}</span>
    <span>当前共 ${items.length} 部（已看 ${appState.userState.watched.length} 部）</span>
  `;

  // 1) 置顶区：我的名单近期更新（仅在“全部”模式、未搜关键字且未选特定厂牌/子分类时置顶展示）
  const wlSection = document.getElementById("watchlist-section");
  const wlGrid = document.getElementById("watchlist-grid");
  const showPinned =
    appState.mode === "all" &&
    !appState.search.trim() &&
    (appState.region === "jp" ||
      (appState.region === "west" && appState.studioFilter === "全部厂牌") ||
      (appState.region === "cn" && appState.cnCatFilter === "全部国产") ||
      (appState.region === "of" && appState.ofCatFilter === "全部OF·微密"));

  const watchlistItems = items.filter((x) => isItemInWatchlist(x));
  if (showPinned && watchlistItems.length > 0) {
    wlSection.hidden = false;
    document.getElementById("watchlist-count").textContent = `共 ${watchlistItems.length} 部`;
    wlGrid.innerHTML = "";
    watchlistItems.slice(0, 16).forEach((item) => wlGrid.appendChild(buildCardEl(item)));
  } else {
    wlSection.hidden = true;
  }

  // 2) 下方主瀑布流：按当天更新往后倒序分组（分页渲染防止海量卡片卡顿）
  const feedEl = document.getElementById("feed-section");
  feedEl.innerHTML = "";

  const pinnedIds = new Set(showPinned ? watchlistItems.slice(0, 16).map((x) => x.id) : []);
  const feedItemsAll = items.filter((x) => !pinnedIds.has(x.id));
  const feedItems = feedItemsAll.slice(0, appState.visibleLimit);
  const remaining = Math.max(0, feedItemsAll.length - feedItems.length);

  const loadMoreWrap = document.getElementById("load-more-wrap");
  const loadMoreBtn = document.getElementById("btn-load-more");
  if (remaining > 0) {
    loadMoreWrap.hidden = false;
    loadMoreBtn.textContent = `加载更多（剩余 ${remaining} 部）`;
  } else {
    loadMoreWrap.hidden = true;
  }

  const emptyEl = document.getElementById("empty-state");
  if (items.length === 0) {
    emptyEl.hidden = false;
    return;
  }
  emptyEl.hidden = true;

  // 按日期分组（数组已按日期倒序）
  const groups = new Map();
  for (const item of feedItems) {
    const d = item.date || todayStr;
    if (!groups.has(d)) groups.set(d, []);
    groups.get(d).push(item);
  }

  for (const [dateStr, groupItems] of groups.entries()) {
    const groupDiv = document.createElement("div");
    groupDiv.className = "date-group";

    const h = document.createElement("h3");
    h.className = "date-heading";
    h.innerHTML = `<span>${escapeHtml(formatDateLabel(dateStr, todayStr))}</span><span class="date-count">${groupItems.length} 部</span>`;

    const grid = document.createElement("div");
    grid.className = "card-grid";
    for (const item of groupItems) {
      grid.appendChild(buildCardEl(item));
    }

    groupDiv.appendChild(h);
    groupDiv.appendChild(grid);
    feedEl.appendChild(groupDiv);
  }
}

function renderDrawerList() {
  const listEl = document.getElementById("drawer-list");
  listEl.innerHTML = "";
  const names = getEffectiveWatchlist(appState.drawerTab);
  for (const name of names) {
    const tag = document.createElement("span");
    tag.className = "name-tag";
    tag.innerHTML = `${escapeHtml(name)} <button title="移除">×</button>`;
    tag.querySelector("button").addEventListener("click", () => {
      removeNameFromWatchlist(appState.drawerTab, name);
    });
    listEl.appendChild(tag);
  }
}

// ---------------- 解锁与启动 ----------------

async function unlockWithPassword(password, remember) {
  const errEl = document.getElementById("lock-error");
  const btn = document.getElementById("unlock-btn");
  errEl.hidden = true;
  btn.disabled = true;
  btn.textContent = "解密中...";

  try {
    const dataRes = await fetch(`./data.enc?t=${Date.now()}`);
    if (!dataRes.ok) throw new Error("未找到加密片单文件 data.enc");
    const encData = await dataRes.json();
    const decrypted = await decryptPayload(encData, password);
    activeSessionPassword = password;
    appState.data = decrypted;

    // 尝试解密云端同步配置 sync.enc（可选）
    try {
      const syncRes = await fetch(`./sync.enc?t=${Date.now()}`);
      if (syncRes.ok) {
        const encSync = await syncRes.json();
        appState.syncCfg = await decryptPayload(encSync, password);
      }
    } catch {
      appState.syncCfg = null;
    }

    if (remember) {
      localStorage.setItem(LS_PASS, password);
    } else {
      localStorage.removeItem(LS_PASS);
    }

    document.getElementById("lock-screen").hidden = true;
    document.getElementById("app").hidden = false;
    loadLocalPrefs();
    loadLocalUserState();
    renderAll();
    pullGistState();
  } catch (err) {
    console.error(err);
    localStorage.removeItem(LS_PASS);
    errEl.textContent = "密码错误或片单数据尚未生成";
    errEl.hidden = false;
    document.getElementById("lock-screen").hidden = false;
    document.getElementById("app").hidden = true;
  } finally {
    btn.disabled = false;
    btn.textContent = "解锁进入";
  }
}

function bindEvents() {
  document.getElementById("unlock-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const pwd = document.getElementById("password-input").value.trim();
    const remember = document.getElementById("remember-check").checked;
    if (pwd) unlockWithPassword(pwd, remember);
  });

  document.querySelectorAll(".region-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      appState.region = btn.dataset.region;
      appState.studioFilter = "全部厂牌";
      appState.cnCatFilter = "全部国产";
      appState.ofCatFilter = "全部OF·微密";
      appState.visibleLimit = PAGE_BATCH_SIZE;
      saveLocalPrefs();
      renderAll();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  });

  document.querySelectorAll(".filter-chips .chip[data-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      appState.mode = btn.dataset.mode;
      appState.visibleLimit = PAGE_BATCH_SIZE;
      renderAll();
    });
  });

  document.getElementById("btn-load-more").addEventListener("click", () => {
    appState.visibleLimit += PAGE_BATCH_SIZE;
    renderAll();
  });

  // 大图预览弹层关闭
  document.getElementById("lightbox-close").addEventListener("click", closeLightbox);
  document.getElementById("lightbox").addEventListener("click", (e) => {
    if (e.target.id === "lightbox") closeLightbox();
  });

  document.getElementById("btn-hide-watched").addEventListener("click", () => {
    appState.hideWatched = !appState.hideWatched;
    saveLocalPrefs();
    renderAll();
  });

  const searchInput = document.getElementById("search-input");
  const clearBtn = document.getElementById("btn-clear-search");
  searchInput.addEventListener("input", () => {
    appState.search = searchInput.value;
    clearBtn.hidden = !appState.search;
    renderAll();
  });
  clearBtn.addEventListener("click", () => {
    appState.search = "";
    searchInput.value = "";
    clearBtn.hidden = true;
    renderAll();
  });

  document.getElementById("btn-reset-filters").addEventListener("click", () => {
    appState.mode = "all";
    appState.hideWatched = false;
    appState.search = "";
    appState.studioFilter = "全部厂牌";
    appState.cnCatFilter = "全部国产";
    appState.ofCatFilter = "全部OF·微密";
    appState.visibleLimit = PAGE_BATCH_SIZE;
    searchInput.value = "";
    clearBtn.hidden = true;
    saveLocalPrefs();
    renderAll();
  });

  document.getElementById("btn-layout").addEventListener("click", () => {
    appState.mobileTwoCol = !appState.mobileTwoCol;
    document.body.classList.toggle("mobile-two-col", appState.mobileTwoCol);
    saveLocalPrefs();
    showToast(appState.mobileTwoCol ? "手机端：双列紧凑视图" : "手机端：单列高清大图");
  });

  document.getElementById("btn-lock").addEventListener("click", () => {
    localStorage.removeItem(LS_PASS);
    location.reload();
  });

  // 抽屉
  const openDrawer = () => {
    appState.drawerTab = appState.region;
    document.querySelectorAll(".drawer-tab").forEach((t) => t.classList.toggle("active", t.dataset.dtab === appState.drawerTab));
    renderDrawerList();
    document.getElementById("drawer-backdrop").hidden = false;
    document.getElementById("watchlist-drawer").hidden = false;
  };
  const closeDrawer = () => {
    document.getElementById("drawer-backdrop").hidden = true;
    document.getElementById("watchlist-drawer").hidden = true;
  };

  document.getElementById("btn-watchlist").addEventListener("click", openDrawer);
  document.getElementById("btn-close-drawer").addEventListener("click", closeDrawer);
  document.getElementById("drawer-backdrop").addEventListener("click", closeDrawer);

  document.querySelectorAll(".drawer-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      appState.drawerTab = tab.dataset.dtab;
      document.querySelectorAll(".drawer-tab").forEach((t) => t.classList.toggle("active", t.dataset.dtab === appState.drawerTab));
      renderDrawerList();
    });
  });

  document.getElementById("add-name-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = document.getElementById("add-name-input");
    if (inp.value.trim()) {
      addNameToWatchlist(appState.drawerTab, inp.value.trim());
      inp.value = "";
    }
  });

  document.getElementById("btn-force-sync").addEventListener("click", async () => {
    await pullGistState();
    await pushGistStateNow();
    showToast("已完成双向同步");
  });
}

// 启动入口
bindEvents();
const savedPass = localStorage.getItem(LS_PASS);
if (savedPass) {
  unlockWithPassword(savedPass, true);
}
