# Decisions

Decisions in force. When one changes, its line changes together with the code.

| Id | Decision | Why | Reconsider when |
|---|---|---|---|
| D-01 | Lindoma has its own reader of the YouTube chat | `pytchat` is archived and no longer finds the channel | YouTube offers a chat interface without a key and a quota |
| D-02 | Silero runs in its own process with its own Python | PyTorch stays out of the application | Silero works without PyTorch |
| D-03 | RVC runs on a separate server of the user | its models are chosen by the user, cannot be pinned and run code when loaded | the models are pinned and safe to load |
| D-04 | No offline mode | chat needs the network, and local voices keep the text on the computer | a source of messages works without the network |
| D-05 | No CUDA | it saves 0.13 s on a usual message and costs a download of 2.1 GB | synthesis is measured to delay the chat |
| D-06 | The HTTP API listens only on this computer and only with `--headless` | it has no user authentication | it gets authentication and a protected transport |
| D-07 | An update is unpacking the ZIP over the old folder | settings and voices stay, and the user needs no tool | an update has to change saved data, or a file left from an old version breaks the program |
| D-08 | A voice of the catalog is pinned by size and SHA-256 | a changed file is found at the download, not on the stream | not planned |
| D-09 | Planned: stress and English words are in one dictionary | the user looks in one place | the two kinds of words need different fields |
| D-10 | Planned: a word of the user is found only as a whole word, a word set finds all forms | `мат` hides «математика», and the user does not expect it | users have to add many forms by hand |
