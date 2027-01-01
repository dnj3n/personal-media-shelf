#!/usr/bin/env node
/**
 * 零依赖 AES-256-GCM (PBKDF2-SHA256) 加解密工具，与浏览器 WebCrypto API 100% 兼容。
 * 用法：
 *   node tools/encrypt.mjs encrypt <input.json> <output.enc> <password>
 *   node tools/encrypt.mjs decrypt <input.enc> <output.json> <password>
 */
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const ITERATIONS = 150000;

function deriveKey(password, salt) {
  return crypto.pbkdf2Sync(password, salt, ITERATIONS, 32, "sha256");
}

function encryptFile(inPath, outPath, password) {
  const plain = fs.readFileSync(inPath);
  const salt = crypto.randomBytes(16);
  const iv = crypto.randomBytes(12);
  const key = deriveKey(password, salt);
  const cipher = crypto.createCipheriv("aes-256-gcm", key, iv);
  const enc = Buffer.concat([cipher.update(plain), cipher.final()]);
  const tag = cipher.getAuthTag();
  // WebCrypto AES-GCM 期望密文末尾直接拼接 16 字节 authTag
  const combined = Buffer.concat([enc, tag]);
  const payload = {
    v: 1,
    alg: "AES-256-GCM",
    iter: ITERATIONS,
    salt: salt.toString("base64"),
    iv: iv.toString("base64"),
    ct: combined.toString("base64"),
  };
  fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
  fs.writeFileSync(outPath, JSON.stringify(payload), "utf8");
  console.log(`[Crypto] 已加密写入 ${outPath} (${fs.statSync(outPath).size} bytes)`);
}

function decryptFile(inPath, outPath, password) {
  const payload = JSON.parse(fs.readFileSync(inPath, "utf8"));
  const salt = Buffer.from(payload.salt, "base64");
  const iv = Buffer.from(payload.iv, "base64");
  const combined = Buffer.from(payload.ct, "base64");
  const tag = combined.subarray(combined.length - 16);
  const ct = combined.subarray(0, combined.length - 16);
  const iter = payload.iter || ITERATIONS;
  const key = crypto.pbkdf2Sync(password, salt, iter, 32, "sha256");
  const decipher = crypto.createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAuthTag(tag);
  const plain = Buffer.concat([decipher.update(ct), decipher.final()]);
  fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
  fs.writeFileSync(outPath, plain);
  console.log(`[Crypto] 已解密到 ${outPath} (${plain.length} bytes)`);
}

const [, , mode, inFile, outFile, passArg] = process.argv;
const password = passArg || process.env.MEDIA_RADAR_PASSWORD || "";

if (!mode || !inFile || !outFile || !password) {
  console.error("用法: node tools/encrypt.mjs <encrypt|decrypt> <in> <out> <password>");
  process.exit(1);
}

if (mode === "encrypt") {
  encryptFile(inFile, outFile, password);
} else if (mode === "decrypt") {
  decryptFile(inFile, outFile, password);
} else {
  console.error(`未知模式: ${mode}`);
  process.exit(1);
}
