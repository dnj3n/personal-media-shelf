#!/usr/bin/env node
/**
 * 纯 GitHub REST API 批量推送脚本（完全不依赖本机安装 git.exe）。
 * 将项目源码与 docs/ 静态页面通过 Git Tree / Commit API 一次性原子推送到指定 GitHub 仓库的 main 分支。
 *
 * 用法：
 *   node tools/push_github.mjs --repo <owner/repo> --token <gh_token> [--message "commit msg"] [--only-data]
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

const IGNORE_DIRS = new Set([".git", ".cache", "__pycache__", "node_modules", ".venv", "venv"]);
const IGNORE_FILES = new Set([".env.local", "_probe.py", "_probe2.py", "data.dev.json"]);

function parseArgs(argv) {
  const opts = { repo: "", token: "", message: "chore: update media shelf", onlyData: false };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--repo") opts.repo = argv[++i];
    else if (a === "--token") opts.token = argv[++i];
    else if (a === "--message") opts.message = argv[++i];
    else if (a === "--only-data") opts.onlyData = true;
  }
  opts.token = opts.token || process.env.GH_TOKEN || process.env.GITHUB_TOKEN || "";
  return opts;
}

function collectFiles(dir, relBase = "") {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (IGNORE_DIRS.has(entry.name) || IGNORE_FILES.has(entry.name)) continue;
    const abs = path.join(dir, entry.name);
    const rel = relBase ? `${relBase}/${entry.name}` : entry.name;
    if (entry.isDirectory()) {
      out.push(...collectFiles(abs, rel));
    } else if (entry.isFile()) {
      if (rel.endsWith(".pyc") || rel.endsWith(".log")) continue;
      out.push({ abs, rel });
    }
  }
  return out;
}

async function ghFetch(url, token, method = "GET", body = null) {
  let lastErr = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const res = await fetch(`https://api.github.com${url}`, {
        method,
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
          "User-Agent": "media-radar-deployer",
        },
        body: body ? JSON.stringify(body) : undefined,
      });
      const text = await res.text();
      let data = null;
      try {
        data = text ? JSON.parse(text) : null;
      } catch {
        data = text;
      }
      if (!res.ok) {
        const err = new Error(`GitHub API ${method} ${url} -> ${res.status}: ${typeof data === "string" ? data : JSON.stringify(data)}`);
        err.status = res.status;
        if (res.status >= 500 && attempt < 3) {
          lastErr = err;
          await new Promise((r) => setTimeout(r, 1500 * attempt));
          continue;
        }
        throw err;
      }
      return data;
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

async function pushOnlyData(repo, token, message) {
  const targets = ["docs/data.enc"];
  if (fs.existsSync(path.join(ROOT, "docs/sync.enc"))) targets.push("docs/sync.enc");
  const thumbDir = path.join(ROOT, "docs/t");
  if (fs.existsSync(thumbDir)) {
    for (const f of fs.readdirSync(thumbDir)) {
      if (f.endsWith(".enc")) targets.push(`docs/t/${f}`);
    }
  }
  for (const rel of targets) {
    const contentB64 = fs.readFileSync(path.join(ROOT, rel)).toString("base64");
    let sha = undefined;
    try {
      const existing = await ghFetch(`/repos/${repo}/contents/${rel}?ref=main`, token);
      sha = existing.sha;
    } catch {
      // 文件不存在则新建
    }
    await ghFetch(`/repos/${repo}/contents/${rel}`, token, "PUT", {
      message,
      content: contentB64,
      sha,
      branch: "main",
    });
    console.log(`[Push] 已更新 ${rel}`);
  }
}

async function pushFullRepo(repo, token, message) {
  const files = collectFiles(ROOT);
  console.log(`[Push] 准备推送 ${files.length} 个文件到 ${repo} (main)...`);

  // 确保仓库非空（空仓库 Git Data API 需要先有一个初始文件）
  let parentSha = null;
  try {
    const ref = await ghFetch(`/repos/${repo}/git/ref/heads/main`, token);
    parentSha = ref.object.sha;
  } catch {
    console.log("[Push] 仓库尚无 main 分支，正在初始化首个提交...");
    const initRes = await ghFetch(`/repos/${repo}/contents/README.md`, token, "PUT", {
      message: "init",
      content: Buffer.from("# Shelf\n").toString("base64"),
      branch: "main",
    });
    parentSha = initRes.commit.sha;
  }

  const treeEntries = [];
  for (const f of files) {
    const raw = fs.readFileSync(f.abs);
    const blob = await ghFetch(`/repos/${repo}/git/blobs`, token, "POST", {
      content: raw.toString("base64"),
      encoding: "base64",
    });
    treeEntries.push({
      path: f.rel,
      mode: "100644",
      type: "blob",
      sha: blob.sha,
    });
  }

  const tree = await ghFetch(`/repos/${repo}/git/trees`, token, "POST", {
    tree: treeEntries,
  });

  const commit = await ghFetch(`/repos/${repo}/git/commits`, token, "POST", {
    message,
    tree: tree.sha,
    parents: [parentSha],
  });

  await ghFetch(`/repos/${repo}/git/refs/heads/main`, token, "PATCH", {
    sha: commit.sha,
    force: true,
  });

  console.log(`[Push] 推送成功！最新 Commit: ${commit.sha.slice(0, 7)}`);
}

const opts = parseArgs(process.argv);
if (!opts.repo || !opts.token) {
  console.error("缺少参数: --repo <owner/repo> 与 --token <gh_token>");
  process.exit(1);
}

if (opts.onlyData) {
  await pushOnlyData(opts.repo, opts.token, opts.message);
} else {
  await pushFullRepo(opts.repo, opts.token, opts.message);
}
