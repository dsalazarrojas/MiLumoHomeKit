# MiLumo Group Sync Development Plan

This document captures the end-to-end plan for adding first-class support for Alexa “group” devices that are created in the macOS/iOS/watchOS clients and persisted back to the MiLumo server.

## Current Backend Capabilities

- MiLumo Alexa devices (with audio or URL commands) execute via `AlexaDeviceManager` and `/alexa-devices/<name>/command`.
- Hue lights are exposed through a separate `/hue-lights` API and controlled by `HueClient`.
- The newest backend changes accept `type: "group"` devices composed of other MiLumo devices, but group execution currently only fans out to MiLumo members.

**Gap:** the server does not yet cascade group commands to Hue members; that logic still lives exclusively inside the Apple apps. Persisted group membership needs to describe both MiLumo and Hue entries, and the backend must call the correct control path for each.

## Product Expectations

1. Users can create, edit, and delete group devices inside the macOS/iOS apps.
2. Group membership is persisted to the MiLumo server so the lightweight web UI and other clients stay in sync.
3. Groups only need the implicit `on`/`off` behavior; no additional commands or audio files are configured.
4. Membership can include existing REST devices, Hue devices, and other groups inside the Apple apps (subject to the current nesting limits) **and the server should be able to replay that mix**. The synced payload therefore needs to identify each member’s type so the backend can call either the Alexa path or the Hue path.

## Client Work Breakdown

### 1. Update REST Models (Apple clients)
- Extend `RESTDeviceResponse`, `RESTDevice`, and related structs to include an optional `members: [GroupMember]` field where `GroupMember` records both the member `id` and `kind` (`"rest"` vs `"hue"`).
- Make `commands` optional so group payloads without audio data decode cleanly.
- Adjust `UnifiedDeviceManager` caching and persistence to store the new properties.
- Version the cached payload (e.g., add a schema version) to migrate existing cached data gracefully.

### 2. REST Device Operations (Apple clients)
- **GET**: expose groups in `restDevices` using the new model.
- **POST / PUT**: when saving a group, encode `type: "group"`, include the annotated `members`, and omit `commands` (send `{}`).
- **DELETE**: no change—deleting a group should issue the existing DELETE call.
- **Error handling**: if the server rejects the update (e.g., invalid member names), surface the error message to the user.

### 3. Group Creation Flow
- When a user creates a group in `GroupedDeviceEditView`, offer a toggle to “Publish to MiLumo server”.
  - Default **on** for new groups so the shared UI stays in sync.
  - For offline-only groups, allow users to disable it (group stays local).
- On save:
  1. Build the `RESTDevice` payload with `type = "group"`, `members` = chosen members, `commands = [:]`.
  2. Call `addRESTDevice` or `updateRESTDevice`, propagating validation errors back into the editor.
  3. If the server call succeeds, also persist the local grouped-device entry (for caching) with a flag linking to the REST record.
- On delete:
  - Offer to remove the server copy and the local cached group.
  - Make sure to handle the case where the server deletes successfully but local persistence fails (retry or warn).

### 4. Member Restrictions
- Maintain the existing nesting guard (`validateGroupNesting`) in the client: maximum depth 3, no circular references.
- When publishing to the server, send the typed member list:
  - `{"kind": "rest", "id": "<MiLumo device name>"}` for Alexa-backed devices.
  - `{"kind": "hue", "id": "<Hue light ID or unique name>"}` for Hue entries.
  - Optionally extend later for VLC/other device families.
- Disallow empty member lists when syncing to the server.

### 5. Offline Support
- If the server is unreachable, allow the user to save the group locally and queue a sync (or warn that sync failed).
- Add a reconciliation step on startup: compare local grouped devices to the server list and merge differences (prompt on conflicts).

### 6. UI / UX Updates
- Mark REST groups distinctly in the device list (badge or icon) so users know they are server-backed.
- In the command UI, disable additional command editing for groups; only show `on/off`.
- When viewing a REST device detail page, display the member list if the device is a group.

### 7. Testing & QA
- Unit tests for REST encoding/decoding of group payloads.
- Integration tests exercising `POST`/`PUT` with mixed member data (can run against the local Flask server in CI).
- Manual QA checklist:
  - Create group, confirm it appears in `curl /alexa-devices` response.
  - Edit membership, re-verify.
  - Delete group, confirm removal from server and clients.
  - Test offline creation and later sync.
  - Validate cascading commands through the server (pressing “On” should toggle each member device in order).

## Backend Enhancements

1. **Schema & validation**
   - Update `ConfigManager` and `AlexaDevice` dataclass to accept `members` as a list of objects (`{"kind": "...", "id": "..."}`) instead of bare strings.
   - Validate that MiLumo members reference known Alexa devices; log and skip unknown entries.
   - Accept Hue member IDs and defer validation to the Hue client (warn if unresolved).

2. **REST API contract**
   - Adjust `/alexa-devices` GET/POST/PUT to emit and accept the richer `members` objects.
   - Ensure legacy payloads (without `members` or with simple arrays) still parse for backward compatibility during rollout.

3. **Execution fan-out**
   - Extend `AlexaDeviceManager`’s group execution to branch on member kind:
     - `rest`: existing Alexa command path.
     - `hue`: call into `HueClient` (or reuse `/hue-lights/<id>/state`) to toggle the referenced light.
   - Preserve cycle detection and partial-failure reporting.
   - Decide on execution order (current behavior is sequential; keep it deterministic).

4. **Status endpoints**
   - Update `/status` or other diagnostics to list group composition including member kinds for easier debugging.

5. **Testing**
   - Add unit tests for mixed group execution (MiLumo only, Hue only, mixed).
   - Integration test using Flask test client to ensure POST/GET round-trips the new schema and command posting triggers both MiLumo and Hue mocks.

## Rollout Considerations

1. Deploy backend changes first (they remain backward compatible).
2. Release updated macOS/iOS/watchOS apps that send typed member lists.
3. Encourage users to re-save existing groups so the server receives full membership data (optional migration script could read cached groups and push them automatically).

## Open Questions

- Should server responses include a generated UUID or timestamp for groups to make conflict detection easier? (Currently only name is available.)
- How do we resolve Hue identifiers reliably (use Hue bridge IDs, friendly names, or a combination)?
- Do we want best-effort behavior when a member is missing (skip and log) or fail the whole command?
- Are there other device families (e.g., VLC) we want to include in the same mechanism later?

Answering these will help finalize the UX copy and any additional backend safeguards.

---

**Summary:** Delivering full parity requires work on both sides. The Apple apps must send the typed member list, and the server must learn how to fan out group commands to both Alexa/MiLumo devices and Hue lights. Once these pieces land, groups created on macOS/iOS/watchOS will behave identically in the static Pi frontend without relying on audio-command fallbacks. 
