# Product

Lindoma reads the chat of a Twitch or YouTube stream aloud. Its user is a streamer who is live.
They are busy and rarely look at the window. The viewers hear the speech, so a bad word or a link
must not be spoken. The computer is often weak, or a game keeps it busy.

## Scope

| In | What is included |
|---|---|
| Chat | Twitch and YouTube, one channel at a time |
| Filters | links and mail addresses, blocked words, pause per viewer, length, age |
| Voices | six engines, local and cloud; own Piper and Kokoro voices; stress dictionary |
| Control | pause, skip, clear, volume, speed, output device, history; a test chat without a stream |
| Setup | portable ZIP, Twitch sign-in in the browser, Russian and English interface |
| System | Windows 10/11 x64. Linux partly, from source |

| Out | Why, or what there is instead |
|---|---|
| Offline mode | [D-04](decisions.md) |
| CUDA, also inside the ZIP | postponed, [D-05](decisions.md) |
| Updater, or a tool that prepares a new copy | [D-07](decisions.md): the new ZIP is unpacked over the old folder |
| Access over the network | [D-06](decisions.md) |

| Not decided | State |
|---|---|
| Kick, plugins | `main` has code for both, but the program does not use it |
| Control of OBS, Stream Deck | never tried with a real OBS or device; the sound reaches OBS without it |
| HTTP API with the mobile panel | controls its own queue, not the one of the window |
| Voice effect (RVC) | works, experimental |
| Writing to the chat: messages, bans, deletions | the Twitch sign-in asks only for the right to read |

Swellzyo192 decides about the code that is there: it gets a story or it is removed. Until then a fix
is welcome, and a new function there starts with a story.

What is in none of the tables is not agreed: start with an issue.

## What we rely on

- A viewer is known by the shown name. Two viewers with one name share the pause.
- The YouTube chat has no official interface that we use, and it can break on any day (D-01).
- The filters compare letters, not the sound: a word written in another way can be heard.

## Stories

"I" is the streamer.

| Id | Story |
|---|---|
| CH-1 | I want to hear my Twitch or YouTube chat, so that I do not have to read it |
| CH-2 | I want the speech to go on after a failure, so that I do not have to watch the window |
| CH-3 | I want the speech to keep up with a fast chat, so that I do not answer old messages |
| CH-4 | I want to hear only the messages to me when the chat is too fast |
| CH-5 | I want to hear who wrote, so that I can answer by name |
| SP-1 | I want words of my choice never spoken, so that viewers cannot make my stream say them |
| SP-2 | I want links and mail addresses not spoken |
| SP-3 | I want a blocked word caught when its letters are replaced by similar ones |
| VO-1 | I want to choose a voice that I like and that my computer can handle |
| VO-2 | I want Russian stress and numbers read correctly |
| VO-3 | I want English words of the chat read so that I understand them |
| VO-4 | Planned (#111): I want `@name` read naturally |
| CO-1 | I want to skip, hold or drop messages at once |
| CO-2 | I want to set volume, speed and output, so that the voice fits the sound of my stream |
| CO-3 | I want to see what was spoken, what was not and why |
| CO-4 | I want to skip and pause with a key, so that I do not leave the game |
| SE-1 | I want to start without installing Python or registering an application |
| SE-2 | I want to try a voice and the filters before the stream |
| SE-3 | I want my settings, voices and sign-in to survive a restart and an update |
| SE-4 | I want to find a setting by a word |
| SE-5 | I want to send a report of a failure without the texts and names of my viewers |
| TR-1 | I want the messages of my viewers to stay on my computer unless I choose a cloud voice |

## Criteria

Test files are in `tests/unit/`. "Rule" is a rule of [message.md](message.md).

| Story | Criterion | How |
|---|---|---|
| CH-1 | A pasted link to a Twitch channel or a YouTube stream connects to that chat | `test_stream_text.py` |
| CH-1 | Messages of a real Twitch channel and of a real YouTube stream sound | Manual: Стрим, «Старт» с каналом Twitch, затем с эфиром YouTube |
| CH-2 | After a lost connection the chat connects again without a click | `test_runtime.py` |
| CH-2 | When a cloud voice does not answer, the message is spoken by the local voice Irina | `test_runtime.py` |
| CH-2 | One failed message does not stop the next one (rule 9) | `test_runtime.py` |
| CH-3 | A message older than the limit, 20 s by default, is not spoken | `test_runtime.py` |
| CH-3 | A second message of one viewer within the pause is not spoken | `test_runtime.py` |
| CH-3 | The pause is 2 s by default; a pause that the user has set stays | `test_filter_settings.py` |
| CH-3 | Equal waiting messages are spoken once (rule 17) | `test_waiting_groups.py` |
| CH-4 | With the switch on, a message that does not address me is not spoken and is counted | `test_stream_text.py`, `test_live_focus.py` |
| CH-5 | When the author changes, the message is spoken as "Alex: hello"; the next one of the same author without the name | `test_author_announcements.py` |
| CH-5 | How a name like `xX_Dragon_123` is read | Open |
| SP-1 | A message with a word of my list or of a chosen word set is skipped, or the word is replaced | `test_message_filters.py`, `test_filter_presets.py` |
| SP-1 | A word of my list is found only as a whole word: `мат` does not hide «математика». The word sets find all forms | `test_message_filters.py`, `test_filter_presets.py` |
| SP-1 | The first start asks whether to block swearing | `test_first_start.py` |
| SP-1 | If the filters cannot be read, Start does not begin the speech | `test_stream_text.py` |
| SP-2 | A link or a mail address is not spoken, with or without `https://` | `test_message_filters.py` (rule 3) |
| SP-3 | With `кот` blocked, `кoт` with a Latin `o` is not spoken; the text of others is unchanged | `test_disguised_words.py`, `test_phrase_page.py` |
| VO-1 | A voice with a published sample can be heard before it is installed | `test_voice_samples.py` |
| VO-1 | The check of the computer advises an engine by its measured speed | `test_calibration.py` |
| VO-1 | An own Piper voice appears in the list and can be removed | `test_local_voices.py` |
| VO-2 | A word of the stress dictionary gets its stress in Russian Piper, Kokoro and Silero voices | `test_stress.py` |
| VO-2 | A Russian Silero voice reads `500$` as «пятьсот долларов» | `test_ru_numbers.py` |
| VO-3 | An English word from my dictionary is read as I wrote it, in the test chat and on the stream | `test_phrase_page.py`, `test_stream_text.py` |
| VO-4 | `@Alex` is read without the sign | Planned |
| CO-1 | Skip stops the current message, and the next one sounds | `test_stream_skip.py` |
| CO-1 | Pause lets the current message finish and holds the next; Clear drops the waiting ones | `test_runtime.py` |
| CO-2 | The master volume acts on the message that sounds now | `test_runtime.py` |
| CO-2 | The voice sounds on the chosen device | Manual: Стрим, Громкость, скорость, устройство вывода |
| CO-3 | The queue shows how many messages were not spoken and the reasons | `test_queue_panel_updates.py` |
| CO-3 | The history has the last 100 spoken messages and no skipped ones | `test_spoken_history.py` |
| CO-4 | With a game in front, the key I chose skips the message or pauses the speech | `test_global_hotkeys.py`; Manual (Windows game in front) |
| SE-1 | `Lindoma.exe` from the unpacked ZIP opens a window without a console | Manual: Запуск, Открыть `Lindoma.exe` |
| SE-1 | The first Twitch sign-in opens the browser and asks for no Client ID | `test_twitch_setup_button.py` |
| SE-2 | Changes in the test chat do not change the stream | `test_phrase_page.py` |
| SE-3 | Channel, voice and volume are the same after a restart | `test_session_settings.py` |
| SE-3 | A new ZIP over the old folder keeps the settings, the voice and the sign-in | Manual: Запуск, Распаковать новый ZIP поверх старой папки |
| SE-4 | A word in Russian or English leads to the setting | `test_settings_search.py` |
| SE-5 | The report has no text of a message, name of a viewer or channel | `test_diagnostics.py` |
| SE-5 | The report has the events before a failure also just after a new log file began | `test_diagnostics.py`, `test_settings_dialog.py` |
| TR-1 | With a local voice no text of a message goes to the network (rule 12) | No test |
| TR-1 | The log has no text of a message by default (rule 10) | `test_logger.py` |

## Limits

| What | Limit | How |
|---|---|---|
| Stop silences the voice | 1 s | `test_stream_skip.py`; for Silero Manual: Silero, «Стоп» во время речи |
| A synthesis that hangs is given up | 10 s by default | `test_message_filters.py`, `test_runtime.py` |
