const WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

export function formatJob(job, lastBooked) {
  const wd = WD[job.weekday] ?? `wd${job.weekday}`;
  const type = job.workout_type || 'class';
  const trainer = job.trainer || '—';
  const booked = lastBooked ? ` last=${lastBooked}` : '';
  const note = job.note ? `\n  ${job.note}` : '';
  return `• ${job.id}  ${wd} ${job.time_hhmm}  ${type} · ${trainer}  club ${job.club_id}${booked}${note}`;
}

export function formatJobs(jobs, lastById) {
  if (!jobs.length) return 'No scheduled jobs in Upstash (ddx:jobs).';
  return jobs.map((j) => formatJob(j, lastById[j.id])).join('\n');
}

/** Parse Europe/Moscow wall time parts from a Date. */
function mskParts(d) {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Europe/Moscow',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
      weekday: 'short',
    })
      .formatToParts(d)
      .filter((p) => p.type !== 'literal')
      .map((p) => [p.type, p.value]),
  );
  const wdMap = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 };
  return {
    year: Number(parts.year),
    month: Number(parts.month),
    day: Number(parts.day),
    hour: Number(parts.hour),
    minute: Number(parts.minute),
    second: Number(parts.second),
    weekday: wdMap[parts.weekday],
  };
}

/** Instant for an MSK civil datetime. */
function fromMsk(year, month, day, hour, minute) {
  // Approximate via UTC then adjust — iterate once using formatter.
  let guess = new Date(Date.UTC(year, month - 1, day, hour - 3, minute, 0));
  for (let i = 0; i < 3; i++) {
    const p = mskParts(guess);
    const want = Date.UTC(year, month - 1, day, hour, minute, 0);
    const got = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
    guess = new Date(guess.getTime() + (want - got));
  }
  return guess;
}

/** Next MSK occurrence for weekday Mon=0 + HH:MM, strictly after `after`. */
export function nextOccurrence(weekday, timeHhmm, after = new Date()) {
  const [hh, mm] = timeHhmm.split(':').map(Number);
  const p = mskParts(after);
  let daysAhead = (weekday - p.weekday + 7) % 7;
  let start = fromMsk(p.year, p.month, p.day, hh, mm);
  start = new Date(start.getTime() + daysAhead * 86400000);
  if (start <= after) {
    start = new Date(start.getTime() + 7 * 86400000);
  }
  return start;
}

export function formatUpcoming(jobs, lastById) {
  if (!jobs.length) return 'No scheduled jobs.';
  const now = new Date();
  return jobs
    .filter((j) => j.enabled !== false)
    .map((j) => {
      const start = nextOccurrence(j.weekday, j.time_hhmm, now);
      const p = mskParts(start);
      const classDate = `${p.year}-${String(p.month).padStart(2, '0')}-${String(p.day).padStart(2, '0')}`;
      const hm = `${String(p.hour).padStart(2, '0')}:${String(p.minute).padStart(2, '0')}`;
      const status = lastById[j.id] === classDate ? 'booked' : 'scheduled';
      return `• ${classDate} ${hm} MSK  ${j.workout_type || 'class'} · ${j.trainer || '—'}  [${status}]`;
    })
    .join('\n');
}

export const HELP = `DDX bot commands:
/start /help — this text
/jobs — scheduled jobs (Upstash)
/upcoming — next class per job
/set_upstash <url> <token> — store Redis REST creds in bot KV
/ping — liveness`;
