# DDX API endpoints and signatures

Scope: search of `/home/ac/ddx/sources` for API endpoints and signatures.

## 1. Result of searching `/home/ac/ddx/sources`

`/home/ac/ddx/sources` holds ~11,700 decompiled Java files (JADX-style output from the APK's `classes.dex` / `classes2.dex`). They are third-party Android/Flutter libraries only:

- Flutter embedding/engine Java (`io.flutter.*`), androidx, Huawei HMS, Yandex runtime, Mindbox (`cloud/mindbox`), AppMetrica, Firebase
- bundled plugins: `co/quis/flutter_contacts`, `com/builttoroam/device_calendar`, `com/shockwave/pdfium`, `app/rive`, `dev/fluttercommunity.plus`, etc.
- obfuscated `defpackage/*` classes

There is **no DDX/DDX-Fitness backend code** in those sources. Verified by grep: no occurrences of
`mobileapi.ddxfitness.ru`, `auth.ddxfitness.ru`, `ddxfitness.ru`,
`/service/mobile_config`, `/verify/get_code`, `/users/verify`, `/clubs`,
`/group_training_time_tables`, `/tiny/group_training_time_table`, `/training-agenda`,
`/v2/group_training_users`, the API query params (`session_id`, `request_id`, `request_source=ddx-fitness.AndroidApp`),
and no OkHttp/Retrofit/HttpURLConnection client for the DDX API. (Incidental matches such as analytics `"session_id"` string constants and a `MethodChannel("fitness.ddx.ddx_fitness")` wire-up in the few app files are not API endpoints.)

## 2. Where the DDX API endpoints and signatures actually are

The DDX app is Dart; its endpoint paths, HTTP methods, and JSON field names were recovered from:

- `/home/ac/.agents/skills/ddx/REFERENCE.md`
- `/home/ac/.agents/skills/ddx/api.py`
- `/home/ac/Downloads/ddx_api/ddx_client.py`
- the APK contents under `/home/ac/ddx/resources/fitness.ddx.ddx_fitness.apk`
- the Dart AOT string table in `/home/ac/ddx/resources/config.arm64_v8a.apk/lib/arm64-v8a/libapp.so` (dumped to `/tmp/opencode/libapp_strings.txt`)

## 3. DDX mobile API endpoints

Base host: `https://mobileapi.ddxfitness.ru`
Auth host: `https://auth.ddxfitness.ru`

Common query required for every mobileapi call:
`session_id=<uuid>&request_id=<uuid>&request_source=ddx-fitness.AndroidApp`

Common headers: `Authorization: Bearer <token>`, `User-Agent: Dart/3.5 (dart:io)`, `Accept: application/json`, `Content-Type: application/json` (JSON on POST/DELETE bodies).

| # | Method | Endpoint | Query params | Request body | Signature notes |
|---|---|---|---|---|---|
| 1 | GET | `/service/mobile_config` | — | — | bootstrap; response `data[0].guest_token` |
| 2 | POST | `/verify/get_code` | — | `{"data":{"contact":"+7...","message_type":"sms","template":"login"}}` | OTP send; client default `template=login` |
| 3 | POST | `/users/verify` | — | `{"data":[{"contact":"+7...","code":"...","operation_type":"verify"}]}` | OTP verify; `operation_type=verify` |
| 4 | POST | `https://auth.ddxfitness.ru/oauth/token` | — | password: `{"type":"password","request_source":"android","login":...,"password":...}`; refresh: `{"type":"refresh","request_source":"android","refresh_token":...}` | auth host |
| 5a | GET | `/cities` | — | — | city catalog (`id`,`name`,`time_zone`); used before club pick |
| 5 | GET | `/clubs` | optional `city_id` | — | clubs list; filter with `city_id` (Москва=`1`) |
| 6 | GET | `/group_training_time_tables` | `club_ids` (repeated), `date_from`, `date_to` | — | timetable range; rows tolerate nested `{date, time_tables:[...]}` shapes |
| 7 | GET | `/tiny/group_training_time_table` | passthrough (`**params`) | — | single tiny timetable |
| 8 | GET | `/training-agenda` | passthrough | — | agenda |
| 9 | GET | `/training-agenda/filters` | — | — | agenda filters (found in app binary strings) |
| 10 | POST | `/v2/group_training_users` | — | `{"group_training_time_table_id": N}` (+ optional `"user_subscription_id": N`) | book |
| 11 | DELETE | `/group_training_time_tables/{id}` | — | — | cancel booking |

Other API-ish paths found in the app's Dart string table (host not confirmed per path):
`/service/config_settings`, `/clubs_visitors/`, `/group_training_time_tables/status`,
`/users/check_birthday`, `/users/measurements/`, `/v2/employees/positions`,
`/v2/payment/create`, `/v2/users/`, `/mobile_api/newbie_onboarding/progress`,
`/mobile_api/videos_processing`, `/calendar_api/v1/events`, `/calendar_api/v1/events_markers`,
`/api/v1/chat/init`, `/api/v1/chat/feedback`, `/api/v1/chat/mark_read`,
`/api/v1/chat/unread_count`, `/api/features/`.

## 4. Request/response signature details

- Response envelope: `{"data": ...}` (clients also add `_http_status`).
- Known JSON field names (from the clients + binary strings):
  `session_id`, `request_id`, `request_source`, `guest_token`,
  `contact`, `code`, `message_type`, `template`, `operation_type`,
  `type`, `login`, `password`, `refresh_token`,
  `club_ids`, `date_from`, `date_to`,
  `group_training_time_table_id`, `user_subscription_id`.
- Timetable row fields (preferred, per skill reference): `id`, `club_start_time`, `booking_start_at`, `group_training.name`, `employee.*`, `free_seats` / `has_free_seats`.

## 5. Client function signatures (`api.py`)

- `guest_token(bootstrap: str | None = None) -> str`
- `password_login(login: str, password: str) -> dict[str, Any]`
- `refresh_token(refresh: str) -> dict[str, Any]`
- `request_otp(guest: str, phone_e164: str, *, message_type: str = "sms", template: str = "login") -> dict[str, Any]`
- `verify_otp(guest: str, phone_e164: str, code: str, *, operation_type: str = "verify") -> dict[str, Any]`
- `clubs(token: str) -> list[dict[str, Any]]`
- `group_training_timetables(token: str, *, club_ids: list[int], date_from: str, date_to: str) -> dict[str, Any]`
- `tiny_timetable(token: str, **params: Any) -> dict[str, Any]`
- `training_agenda(token: str, **params: Any) -> dict[str, Any]`
- `training_agenda_filters(token: str) -> dict[str, Any]`
- `book(token: str, group_training_time_table_id: int, user_subscription_id: int | None = None) -> dict[str, Any]`
- `cancel_booking(token: str, timetable_id: int) -> dict[str, Any]`

(`ddx_client.py` variant: `verify_otp(phone_e164: str, code: str, *, operation_type: str = "verify") -> dict[str, Any]` — it fetches a guest token internally.)
