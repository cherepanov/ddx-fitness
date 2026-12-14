/** Only this Telegram user may run bot commands. */
export const ALLOWED_CHAT_ID = 83851435;

export function isAllowed(message) {
  return message?.chat?.id === ALLOWED_CHAT_ID;
}
