# Optional message author announcement

Under **Settings → Pronunciation**, select **Never** (default), **Always**, or
**When the author changes**. Saving applies to the next live-chat connection.
Test Chat is unchanged: it has no viewer identity. Duplicate grouping is inactive for Always and When the author changes, even if its preference is saved, so distinct viewers are not silently attributed to one author. The same voice reads the
name and message as a single utterance; Skip cancels that utterance rather than
queuing a separate name. The approved message and author remain separate in the
queue and completed history.

The change mode tracks the last completed, announced author in one session.
A skipped, cancelled or failed playback does not establish a new author.
If the optional name could not be included, the next eligible message can
announce it. A voice change does not by itself change the author. With change
mode enabled, speculative synthesis is restricted to the immediate successor;
the cached phrase is reused only when it matches the actual playback outcome.

Author recognition uses the platform and bounded existing display name. The
current normalized chat event does not expose stable viewer IDs; distinct
viewers sharing the same display name within one platform may therefore be
indistinguishable in this mode. No extra lookups, account metadata, persistence,
or diagnostic records are added.

Names with unsafe characters, addresses, markup, disallowed spellings, unknown
Russian-voice representations or excessive length are omitted without removing
an approved message. Silero v5.6 can approximate eligible ASCII English name
tokens locally using the existing bounded pronunciation resource; this is not
native English. The original and transformed name, composition and final Silero
text are checked against the existing content policy, including word matches at
the join. The composed phrase must fit the configured stream limit; the message
is not shortened to make room for a name.

For an explicitly selected cloud voice, enabling author announcements also
allows the cloud service to receive the approved spoken name. The setting
shows this disclosure and defaults to Never. Local voices remain local.
