# Backend change: show arrival alerts while the client app is open (push v2)

Branch: `pusher_integration`. This builds on the push notifications already implemented there
(`orion/services/push_manager.py`, `routes/push_routes.py`, the push hook in
`NotificationManager.create_for_user`). Don't change how those work. This adds one optional
key to the push payload and sets it on two notifications.

## Background (read first)

- Every saved in-app notification is also sent as an Expo push to the recipient's phones.
  `push_manager.build_message(token, record)` builds each message from the
  `NotificationRecord`.
- When the mobile app is **open**, it hides every incoming push. It shows an in-app toast
  instead, triggered by the Pusher "created" event for the same notification. Showing both
  would alert the user twice.
- A **client** must confirm that a guard has arrived before the guard can start the shift. A
  toast disappears after a few seconds and is easy to miss, so a waiting guard can be stuck.
  These alerts need to appear as a real system notification (an Android heads-up banner with
  sound) **even while the client app is open**.
- The mobile app already supports this. When a push has `data.foreground == "1"`, the app
  shows it while open, and it skips its own toast for any notification whose `metadata` has
  `push_foreground: true`. It reads that from `GET /api/notifications`, which already returns
  `metadata` as stored. The backend only needs to set the flag and pass it through.

**Design rule:** the backend decides which alerts interrupt an open app. The flag lives in the
notification's own `metadata`, next to the code that creates the alert. Then one value drives
both the push payload and the app's toast suppression, and the two can't disagree.

## 1. Add `foreground` to the push payload

File: `orion/services/push_manager.py`, function `build_message`.

Add one key to the `data` dict:

```python
"data": {"v": "1", "notification_id": str(record.id),
         "source_module": str(record.source_module or ""),
         "action_url": str(record.action_url or ""),
         "request_id": str(metadata.get("request_id") or ""),
         "assignment_id": str(metadata.get("assignment_id") or ""),
         "foreground": "1" if metadata.get("push_foreground") else ""},
```

**Why:**
- The app reads this key while it is open to decide whether to show the push.
- The value must be a **string**. FCM's data map only allows strings, which is why every other
  key here is wrapped in `str(...)`.
- Keep the payload version `v` at `"1"`. This is an added optional key, and older app builds
  ignore it, so it isn't a breaking change.

Change nothing else in the message. Both notifications below have
`source_module="requests"`, so they already get `priority: "high"` and the
`job-updates-v1` channel (high importance). That is what makes Android show them as a
heads-up banner.

## 2. Mark the two client arrival notifications

Add `"push_foreground": True` to the `metadata` of these two notifications. Leave their title,
message, recipients and every other field unchanged.

### 2.1 Guard checked in

File: `orion/api/interactive/request_shift_manager/request_shift_manager.py`, at the end of
`check_in_shift_slot`:

```python
await NotificationManager.get_instance().create_for_tenant_admin_users(
    tenant_id=request_record.client_tenant_id,
    title="Guard arrived on site",
    ...
    metadata={"request_id": str(request_record.id), "shift_id": str(shift_record.id),
              "slot_id": str(slot_record.id), "push_foreground": True},
)
```

**Why:** this is the moment the client needs to act. The guard is on site and can't start
until the client confirms.

### 2.2 Reminder that confirmation is still pending

File: `orion/management/managers/request_shift_maintenance_manager.py`, in
`_send_client_arrival_confirmation_reminders` (`title="Arrival confirmation pending"`,
`reminder_type: "client_arrival_confirmation_due"`): add `"push_foreground": True` to its
`metadata` dict.

**Why:** the reminder only fires when the first alert was missed, so it needs to be the
hardest to miss.

### Don't flag anything else

**Why:** every flagged alert interrupts whatever the user is doing in the app. Adding the flag
to more notifications is a product decision, so check with the mobile team first.

Don't flag the guard-side "Arrival confirmed" notification either: a toast is enough for that.

## 3. Tests

In `tests/test_push_manager.py`, next to the existing `build_message` tests:

- `metadata={"push_foreground": True}` gives `data["foreground"] == "1"`.
- No flag (and `metadata=None`) gives `data["foreground"] == ""`.
- Every `data` value is still a `str`.

In `tests/test_request_shift_manager.py`, in the check-in test that asserts
`"Guard arrived on site" in titles`, also assert that notification's
`metadata["push_foreground"] is True`. Do the same for the arrival-reminder test if one exists.
If none does, add a small one for `_send_client_arrival_confirmation_reminders`.

Run the full existing suite to confirm nothing else changed.

## 4. Contract with the mobile app (updated)

| Item | Value |
|---|---|
| `data` keys (all strings) | `v`, `notification_id`, `source_module`, `action_url`, `request_id`, `assignment_id`, `foreground` |
| `data.foreground` | `"1"` to show the push while the app is open, otherwise `""` |
| Notification `metadata.push_foreground` | `true` on the alerts that use it; the app skips its in-app toast for them |
| Payload version | still `v = "1"` |

Renaming `foreground` or `push_foreground` breaks the app silently. The alert would go back
to a toast, or show twice.
