# iOS/macOS Group Sync Update Guide

This note documents the client-side work required for the MiLumo Apple apps (macOS, iOS, watchOS, widgets) to interoperate with the new backend support for mixed (MiLumo + Hue) groups. The goals are:

1. Persist group definitions to the server so the Raspberry Pi web UI and other lightweight clients can mirror the same group roster.
2. Allow the Pi to cascade `on/off` commands across both MiLumo and Hue members, matching the behavior already present in the native apps.
3. Keep the existing local-only (cached) workflow working for users who are offline or choose not to sync.

## 1. Data Model Changes

- Extend `RESTDeviceResponse`, `RESTDevice`, and all related DTOs/structs to carry an optional `members: [GroupMember]` array where:
  ```swift
  struct GroupMember: Codable, Identifiable {
      enum Kind: String, Codable { case rest, hue }
      var kind: Kind
      var id: String          // REST device name or Hue light ID
      var displayName: String? // optional convenience label for UI
  }
  ```
- Mark `commands` as optional; groups created for mixed control do not include audio files.
- Bump any cached schema version used in `UnifiedDeviceManager` so older payloads can be migrated (existing groups stored as `String` identifiers should be mapped to `[GroupMember(kind: .rest, id: ...)]`).

## 2. REST Client Updates

- `GET /alexa-devices`: parse the new `members` payload. If the server returns plain string lists (older firmware), continue to support the legacy format by wrapping them in `.rest`.
- `POST /alexa-devices` / `PUT /alexa-devices/<name>`:
  - When saving a group, send `type: "group"`, `commands: {}` (or omit), and the array of typed members.
  - Keep the legacy request path for pure MiLumo devices unchanged.
- `DELETE /alexa-devices/<name>`: no changes required beyond standard error handling.
- Command execution: no changes. `POST /alexa-devices/<device>/command` still accepts `{ "command": "on" }` and now fans out on the server.

## 3. Group Editing Workflow

- In `GroupedDeviceEditView`, introduce a “Sync to Pi” toggle (default ON). When enabled, the save path should:
  1. Convert member selections into `[GroupMember]` with the correct kind:
     - MiLumo devices → `.rest` (use the REST device names as IDs).
     - Hue lights → `.hue` (use Hue light IDs; optionally fall back to names if IDs aren’t surfaced to the UI).
  2. Upload the group via `addRESTDevice`.
  3. Persist the local `GroupedDevice` entry with metadata noting it is server-backed (for offline reconciliation).
- For Hue members that exist only in the Hue app state, store their Hue IDs as provided by `HueClient` so the server can resolve them.
- If the server call fails (e.g., Pi offline), allow the user to save the group locally and try again later (queue a retry / surface a banner).

## 4. Migration & Re-saving Existing Groups

- Legacy groups (like “Cena”) were never saved to the server. With the new data model:
  - On first launch post-update, load the cached groups and prompt the user to “sync” them. This can be as simple as showing a banner: “Re-save your groups so the Raspberry Pi web UI can see them.”
  - When the user edits and saves the group, the app will POST the new typed membership to the server.
- Automatic push is optional but recommended: iterate through cached groups, generate typed member lists, and call `addDevice/updateDevice` in the background (retry with exponential backoff). Confirm success before marking the group as synced.

## 5. UI/UX Adjustments

- Show the member kinds in the UI (e.g., add “(Hue)” badge next to Hue members) so users understand what will be cascaded on the Pi.
- In REST device detail screens, display the member list when `type == "group"`. Provide actions to refresh or re-sync.
- When a user chooses to keep a group local-only, note that “The Raspberry Pi UI will not see or run this group.”

## 6. Offline & Error Handling

- When the Pi is unreachable:
  - Warn the user that changes are stored locally and will sync once the server responds.
  - Keep the existing local cascading behavior so the group still works inside the Apple apps.
- When sending a member that the Pi doesn’t recognize (e.g., stale Hue ID), handle the 400/404 response and guide the user to refresh their light/device list.

## 7. Tests & QA

- Unit tests for encoding/decoding `GroupMember`.
- REST client integration test against a local Flask server running the new backend to verify:
  - `addDevice` with mixed members.
  - `updateDevice` after editing membership.
  - `GET` returns the member kinds that were sent.
- Manual QA checklist:
  1. Create a new mixed group (Hue + MiLumo).
  2. Confirm the Pi web UI shows the group and toggles both types.
  3. Toggle the group from macOS/iOS and ensure the Raspberry Pi’s web UI updates after a refresh.
  4. Delete the group and verify it disappears from the Pi.

## 8. Summary

The backend is ready to execute mixed groups; the remaining work in the Apple apps is to:

1. Emit the richer `members` payload when groups are saved.
2. Parse the new `members` field on reads.
3. Update the local models and UI to understand member kinds.
4. Encourage users to re-save existing groups (or auto-sync them) so the Pi receives the required metadata.

Once these steps are complete and users re-save their groups, the Raspberry Pi frontend will behave exactly like the macOS/iOS/watchOS apps—no more reliance on custom audio files for multi-device scenes. 
