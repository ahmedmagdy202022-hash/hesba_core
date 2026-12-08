# حسبة — المكالمات (Hesba Calls)

A small Android companion app that replaces the MacroDroid macro of «مين بيتصل؟» (R-CALLER-001).
When a call comes in on the shop's phone, the app posts the caller's number to the secret address of the
shop's line in Hesba (`https://<host>/restaurant/calls/in/<token>/`, field `number`), and a caller card pops up on the cashier screens.

The app only listens. It never blocks, silences or rejects a call: the screening response is always "allow", and it is sent before anything else.

## What it does

- **Pairing:** scan the QR code on Hesba's «ربط موبايل المحل» page (or paste the address by hand). The address is a secret: it is kept in
  `EncryptedSharedPreferences`, never logged, never backed up, and only its host is shown on the screen.
- **Call screening role:** asks for `ROLE_CALL_SCREENING` through the system dialog. Android then calls `HesbaCallScreeningService` for every call.
- **Contacts permission:** asks for `READ_CONTACTS`. Android passes a call to a screening app only when the number is **not** in the phone's contacts,
  unless the app holds this permission (see the `CallScreeningService` documentation). The app never reads or sends contacts.
- **Sending:** for incoming calls only, the number goes to a background WorkManager job (needs a network, backs off 10 s / 20 s / 40 s,
  at most 4 tries, dropped after two minutes since a call card that old is useless). Timeouts are 10 s. Hesba itself answers the same number
  within 60 s as one call and limits a line to 30 requests a minute.
- **Status screen:** role held or not, contacts permission, the host it sends to, the last send time and result, «جرّب» (sends the test number `+201000000000`
  so a card appears in Hesba) and «افصل» (clears the stored address).

Arabic is the default language (RTL); English strings are in `values-en`.

## Build

Needs JDK 17 and the Android SDK (platform 34). From this folder:

```
./gradlew testDebugUnitTest assembleDebug
```

The APK is `app/build/outputs/apk/debug/app-debug.apk` (debug-signed only). The Gradle wrapper is committed (Gradle 8.7, wrapper jar checked
against the official checksum). CI (`.github/workflows/android-caller.yml`) builds it on every pull request that touches `android/caller/**`
and uploads it as the `hesba-calls-debug-apk` artifact.

No keystore or secret is committed. A release build, if ever shipped, needs its own signing set up outside the repository.

To test against a local Hesba from the emulator, use `http://10.0.2.2:8000/restaurant/calls/in/<token>/` (plain `http` is accepted only for `10.0.2.2` and `localhost`).

## Install on the shop's phone

1. Copy `app-debug.apk` to the phone (or download the CI artifact on it).
2. Open it and allow «Install unknown apps» for the app you opened it from (Settings > Apps > Special access).
3. Open «حسبة — المكالمات».

## Pair

1. In Hesba open «المكالمات» > «ربط موبايل المحل» and press «اعمل الرابط». The address and its QR code appear once.
2. In the app press «امسح الكود» and scan it (or paste the address and press «احفظ الرابط»).
3. Press «فعّل التطبيق للمكالمات» and choose Hesba Calls in the system dialog.
4. Press «اسمح بجهات الاتصال» and allow.
5. Press «جرّب»: a test card should show on the cashier screens. Then call the shop's phone from another number.

If the address changes in Hesba, the old one stops working: press «افصل» and pair again.

## Limits

- Android 10 or newer (call screening role).
- Regular phone calls only. WhatsApp and other app calls are not seen.
- iPhone is not possible: iOS gives apps no way to see incoming calls.
- «جرّب» goes through the real receiver, which merges the same number within 60 seconds: a second try inside a minute says sent but shows no new card.
- Needs internet on the phone; a send is retried for about two minutes, then dropped.
- The caller's number is held briefly in WorkManager's local queue until the send finishes. Nothing is sent anywhere but the Hesba address.
- Some phone makers' battery savers kill background work: set the app to "Unrestricted" battery if cards come late.
