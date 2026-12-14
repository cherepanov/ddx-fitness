import { fetch, kv } from 'sdk';
import * as secrets from './secrets.js';

const KV_KEY = 'ddx:upstash';

function quote(part) {
  return encodeURIComponent(String(part));
}

export async function getUpstashConfig() {
  if (secrets.UPSTASH_REDIS_REST_URL && secrets.UPSTASH_REDIS_REST_TOKEN) {
    return {
      url: String(secrets.UPSTASH_REDIS_REST_URL).replace(/\/$/, ''),
      token: String(secrets.UPSTASH_REDIS_REST_TOKEN),
    };
  }
  const cfg = await kv.get(KV_KEY);
  if (cfg?.url && cfg?.token) {
    return { url: String(cfg.url).replace(/\/$/, ''), token: String(cfg.token) };
  }
  return null;
}

export async function setUpstashConfig(url, token) {
  await kv.set(KV_KEY, {
    url: String(url).replace(/\/$/, ''),
    token: String(token),
  });
}

/** Run an Upstash REST command (GET /CMD/arg/…). */
export async function redisCmd(...parts) {
  const cfg = await getUpstashConfig();
  if (!cfg) {
    throw new Error('Upstash not configured. Send /set_upstash <url> <token>');
  }
  const path = parts.map(quote).join('/');
  const res = await fetch(`${cfg.url}/${path}`, {
    headers: { Authorization: `Bearer ${cfg.token}` },
  });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`upstash HTTP ${res.status}: ${body}`);
  }
  const payload = await res.json();
  if (payload && typeof payload === 'object' && payload.error) {
    throw new Error(`upstash: ${payload.error}`);
  }
  return payload?.result;
}

export async function getJobs() {
  const raw = await redisCmd('GET', 'ddx:jobs');
  if (raw == null || raw === '') return [];
  const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
  return Array.isArray(parsed) ? parsed : [];
}

export async function getLastBooked(jobId) {
  const v = await redisCmd('GET', `ddx:job:${jobId}:last_booked_for`);
  return v == null ? null : String(v);
}
