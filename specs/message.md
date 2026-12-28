# Message

From the chat to the sound: the order of the steps, what must stay true, and the states of a
session. The marks are explained in [README.md](README.md).

## Path

```
receive      from Twitch or YouTube
moderate     the whole text, then the cut
wait         order, pause, age
prepare      the text for the engine
synthesize   with a fallback for a cloud voice
effect
play
remember     only what was played to the end
```

Order of the text steps. A new step takes its place here:

1. The whole message: links -> cooldown -> words -> addressed to the streamer? -> cut, then the
   links and words again. Only a message that passed all of it starts the cooldown. The result is
   the shown text: the queue, the history and the grouping use only it.
   Planned: addressed to the streamer, grouping.
2. For the engine: mentions -> author name -> replaced English words -> numbers and symbols ->
   stress. Links and words are checked again after the last step that changed the text.
   Planned: mentions, author name, English words. Broken: links are not checked after stress.

- Planned: lookalike letters belong to the comparison with the blocked words and never change the
  text.
- The length limit counts the text of the viewer, not what the program adds.
- If the viewer's own text fails the check after words or numbers were replaced, the filter
  setting decides; if it became too long, the message is dropped.
- Planned: the name of the author is spoken when the author changes, as "Alex: hello". It is left
  out if it is blocked, or if name and message are longer than 1000 characters together.

Settings:

- A setting has one control.
- A session keeps the filters and the queue settings it started with. Speed, stress words and the
  effect apply from the next message prepared, the volume of a voice from the next one played, the
  master volume at once. Planned: "only messages to me" applies to the messages received after
  the switch.

## Rules

Each rule names its tests in `tests/unit/` or has a mark. The rules are about a chat session. The
test chat has no cooldown, addressing or author name and follows 2-4 and 12.

1. Every non-empty message is counted once: as spoken or with one reason. Messages left at Stop
   are not counted. A message the user skipped counts only as skipped, whatever its synthesis or
   check returns later. Broken: it is counted twice. No test. All reasons are in one list, which
   the queue panel and the diagnostics read. Broken: three lists.
2. A blocked word never reaches an engine, not even one formed by the cut, a replacement, an
   addition, numbers or stress. `test_stream_text.py`, `test_filter_presets.py`,
   `test_silero_text.py`, `test_stress.py`
3. The same holds for a link and a mail address, however it is written: they are searched in the
   same form of the text as words, without stress marks and invisible characters, and a wide sign
   counts as the usual one. `asp.net` and `main.py` are not links. Broken: this is done only for
   words. No test.
4. With the optional steps off, Piper, Kokoro and Edge get the shown text; only stress marks may
   differ. An effect that is off leaves the sound as it is. `test_stream_text.py`,
   `test_voice_effect.py`
5. Skip drops only the message whose turn it is, Clear only the waiting ones, and Pause
   lets the current one finish. `test_stream_skip.py`, `test_clear_accounting.py`, `test_runtime.py`
6. Messages are spoken in the order of arrival. A full queue loses its oldest message; one whose
   turn has come is no longer in the queue. `test_runtime.py`
7. A message does not age during a pause or while the voice loads. `test_runtime.py`,
   `test_stream_text.py`
8. An engine never runs two calls at once, and two messages never sound at once. `test_speech.py`,
   `test_runtime.py`
9. A failed synthesis or playback costs one message; three in a row end the session with an error.
   A failed effect costs only the effect. An error in a slot does not close the application.
   `test_runtime.py`, `test_internal_error.py`, `test_voice_effect.py`
10. The log has no text of a message unless the user turned on both `DEBUG` and `log_full_text`,
    and never a secret, the name of a viewer or the channel. `test_logger.py`
    Broken: names and channel are written.
11. The window opens no port, except the loopback callback during the browser sign-in. No test.
12. Only a cloud voice sends the text to the network. No test. A local voice is never replaced by a
    cloud one, and the effect sends the sound only to this computer. `test_speech.py`,
    `test_voice_effect.py` Planned: the name of a viewer goes to a cloud voice only if the user
    turned names on.
13. A voice of the catalog comes only from the listed hosts and is installed only if its size and
    SHA-256 match. An own voice is checked only against the data of its author.
    `test_model_transport.py`
14. Settings of an older version keep their effect. Unreadable filters stop Start instead of
    turning the filters off. `test_filter_settings.py`, `test_stream_text.py`
15. A new option is off in existing settings. While it is off, the text, the sound and the order
    are the same as without it. Each new option brings a test of this.
16. Planned: speech prepared ahead is made again if a message lost before it changes its text,
    for example the author name.
17. Planned: a group joins only waiting messages with the same shown text, keeps the place of the
    first and the age of the newest, and counts the joined ones with their own reason. While
    author names are on, nothing is grouped.
18. The window never waits for the network or for synthesis. No test.

## Session

| State | Moves to |
|---|---|
| stopped | connecting on Start; the voice loads at the same time, and messages wait for it |
| connecting | connected; reconnecting after a temporary error; stopped after a fatal one |
| connected | reconnecting when the connection is lost; finishing when the broadcast is over; stopped when the access is revoked |
| reconnecting | connected; stopped after a fatal error; YouTube also when its attempts run out, Twitch tries until Stop |
| finishing | stopped when the queue is empty |

Stop, repeated failures and a voice that does not load lead to stopped from every state. Pause is a
switch beside the states: messages keep arriving.

At a bad moment:

| What happens | Current message | Waiting messages |
|---|---|---|
| Skip during the synthesis | its sound is thrown away | the next one follows |
| the connection is lost | is spoken | are spoken during the attempts |
| Stop or a fatal error | stops | dropped, not counted |
