import { api } from 'sdk';
import { isAllowed } from '../lib/auth.js';
import { HELP, formatJobs, formatUpcoming } from '../lib/format.js';
import { getJobs, getLastBooked, setUpstashConfig } from '../lib/upstash.js';

async function reply(chatId, text) {
  await api.sendMessage({ chat_id: chatId, text });
}

async function lastById(jobs) {
  const out = {};
  for (const j of jobs) {
    out[j.id] = await getLastBooked(j.id);
  }
  return out;
}

export default async function (message) {
  const text = (message.text || '').trim();
  if (!text) return;

  const chatId = message.chat.id;
  if (!isAllowed(message)) {
    await reply(chatId, 'Unauthorized.');
    return;
  }

  const [cmd, ...rest] = text.split(/\s+/);
  const command = cmd.split('@')[0].toLowerCase();

  try {
    if (command === '/start' || command === '/help') {
      await api.setMyCommands({
        commands: [
          { command: 'help', description: 'Command list' },
          { command: 'jobs', description: 'List scheduled jobs' },
          { command: 'upcoming', description: 'Next classes' },
          { command: 'ping', description: 'Liveness' },
        ],
      });
      await reply(chatId, HELP);
      return;
    }

    if (command === '/ping') {
      await reply(chatId, 'pong');
      return;
    }

    if (command === '/jobs') {
      const jobs = await getJobs();
      const map = await lastById(jobs);
      await reply(chatId, formatJobs(jobs, map));
      return;
    }

    if (command === '/upcoming') {
      const jobs = await getJobs();
      const map = await lastById(jobs);
      await reply(chatId, formatUpcoming(jobs, map));
      return;
    }

    if (command === '/set_upstash') {
      const url = rest[0];
      const token = rest[1];
      if (!url || !token) {
        await reply(chatId, 'Usage: /set_upstash <UPSTASH_REDIS_REST_URL> <TOKEN>');
        return;
      }
      await setUpstashConfig(url, token);
      await reply(chatId, 'Upstash config saved in bot KV.');
      return;
    }

    await reply(chatId, `Unknown command. ${HELP}`);
  } catch (err) {
    await reply(chatId, `Error: ${err?.message || err}`);
  }
}
