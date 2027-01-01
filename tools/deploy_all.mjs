#!/usr/bin/env node
/**
 * 零依赖一键初始化与同步脚本（纯 Node + GitHub REST API，不依赖 git.exe 或 gh.exe）。
 * 用法：
 *   node tools/deploy_all.mjs --token <gh_token> --password <pass> [--repo-name personal-media-shelf]
 */
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

function parseArgs(argv) {
  const out = { token: "", password: "", repoName: "personal-media-shelf", skipScrape: false };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--token") out.token = argv[++i];
    else if (a === "--password") out.password = argv[++i];
    else if (a === "--repo-name") out.repoName = argv[++i];
    else if (a === "--skip-scrape") out.skipScrape = true;
  }
  out.token = (out.token || process.env.GH_TOKEN || "").trim();
  return out;
}

async function gh(url, token, method = "GET", body = null) {
  let lastErr = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const res = await fetch(`https://api.github.com${url}`, {
        method,
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
          "User-Agent": "media-shelf-setup",
        },
        body: body ? JSON.stringify(body) : undefined,
      });
      const text = await res.text();
      let json = null;
      try {
        json = text ? JSON.parse(text) : null;
      } catch {
        json = text;
      }
      if (!res.ok) {
        const err = new Error(`GitHub API ${method} ${url} -> ${res.status}: ${typeof json === "string" ? json : JSON.stringify(json)}`);
        err.status = res.status;
        if (res.status >= 500 && attempt < 3) {
          lastErr = err;
          await new Promise((r) => setTimeout(r, 1500 * attempt));
          continue;
        }
        throw err;
      }
      return json;
    } catch (err) {
      lastErr = err;
      if (err.status && err.status < 500) throw err;
      if (attempt < 3) {
        await new Promise((r) => setTimeout(r, 1500 * attempt));
      }
    }
  }
  throw lastErr;
}

const opts = parseArgs(process.argv);
if (!opts.token || !opts.password) {
  console.error("缺少 --token 或 --password");
  process.exit(1);
}

const user = await gh("/user", opts.token);
const owner = user.login;
const repoFull = `${owner}/${opts.repoName}`;
console.log(`[1/6] GitHub 账号已确认: ${owner}`);

// 2. 创建或复用 Secret Gist
fs.mkdirSync(path.join(ROOT, ".cache"), { recursive: true });
const envLocalPath = path.join(ROOT, ".env.local");
let gistId = "";
if (fs.existsSync(envLocalPath)) {
  const m = fs.readFileSync(envLocalPath, "utf8").match(/^SYNC_GIST_ID=(.+)$/m);
  if (m) gistId = m[1].trim();
}
if (!gistId) {
  const initState = JSON.stringify(
    {
      version: 1,
      watched: [],
      hidden: [],
      custom_jp_add: [],
      custom_jp_remove: [],
      custom_west_add: [],
      custom_west_remove: [],
      updated_at: new Date().toISOString(),
    },
    null,
    2
  );
  const gist = await gh("/gists", opts.token, "POST", {
    description: "Media Shelf Sync State (Private)",
    public: false,
    files: {
      "media_radar_state.json": { content: initState },
    },
  });
  gistId = gist.id;
  console.log(`[2/6] 已创建私人同步 Secret Gist: ${gistId}`);
} else {
  console.log(`[2/6] 复用已有 Secret Gist: ${gistId}`);
}

// 3. 加密同步配置到 docs/sync.enc
const syncPlain = path.join(ROOT, ".cache", "sync_plain.json");
fs.writeFileSync(syncPlain, JSON.stringify({ gistId, token: opts.token }), "utf8");
execFileSync("node", [path.join(ROOT, "tools", "encrypt.mjs"), "encrypt", syncPlain, path.join(ROOT, "docs", "sync.enc"), opts.password], {
  stdio: "inherit",
});
fs.rmSync(syncPlain, { force: true });
console.log("[3/6] 已生成加密同步配置 docs/sync.enc");

// 4. 抓取并加密最新片单
if (!opts.skipScrape) {
  console.log("[4/6] 正在抓取最新日本 Jable 与欧美精选片单...");
  execFileSync("python", [path.join(ROOT, "scraper", "build_data.py"), "--password", opts.password, "--jable-pages", "5"], {
    stdio: "inherit",
    env: { ...process.env, SYNC_GIST_ID: gistId, SYNC_GIST_TOKEN: opts.token },
  });
} else {
  console.log("[4/6] 跳过抓取，直接加密现有缓存...");
}

// 5. 创建仓库（若不存在）并推送全部文件
try {
  await gh(`/repos/${repoFull}`, opts.token);
  console.log(`[5/6] 仓库 ${repoFull} 已存在，直接更新推送...`);
} catch (err) {
  if (err.status === 404) {
    await gh("/user/repos", opts.token, "POST", {
      name: opts.repoName,
      description: "Personal Media Shelf",
      private: false,
      auto_init: false,
    });
    console.log(`[5/6] 已创建仓库 ${repoFull}`);
    await new Promise((r) => setTimeout(r, 2000));
  } else {
    throw err;
  }
}

execFileSync(
  "node",
  [path.join(ROOT, "tools", "push_github.mjs"), "--repo", repoFull, "--token", opts.token, "--message", "feat: deploy personal media shelf"],
  { stdio: "inherit" }
);

// 6. 开启 GitHub Pages (main /docs)
try {
  await gh(`/repos/${repoFull}/pages`, opts.token, "POST", {
    source: { branch: "main", path: "/docs" },
  });
} catch {
  try {
    await gh(`/repos/${repoFull}/pages`, opts.token, "PUT", {
      source: { branch: "main", path: "/docs" },
    });
  } catch (e) {
    console.warn("[Pages] 已开启或稍后自动生效:", e.message);
  }
}

// 保存本机 .env.local 供日后双击本地同步使用（无须 gh.exe）
const envText = [
  `MEDIA_RADAR_REPO=${repoFull}`,
  `MEDIA_RADAR_PASSWORD=${opts.password}`,
  `SYNC_GIST_ID=${gistId}`,
  `SYNC_GIST_TOKEN=${opts.token}`,
].join("\n") + "\n";
fs.writeFileSync(envLocalPath, envText, "utf8");

console.log("\n==============================================");
console.log(`  部署完成！专属网址: https://${owner}.github.io/${opts.repoName}/`);
console.log(`  Gist ID: ${gistId}`);
console.log("==============================================");
