# VersionPulse

[简体中文](README.md) · [Download v0.1.0](https://github.com/Seng-max/versionpulse-local/releases/tag/v0.1.0) · [Report a bug](https://github.com/Seng-max/versionpulse-local/issues/new/choose)

Compare resource use before and after an application update on the same Windows PC. This is not a background monitor.

1. Unzip the Windows x64 release and run **VersionPulse.exe**. Keep the console open. **示例数据** shows synthetic data; **本机记录** shows the local library.
2. Before updating, repeat a specific workload. Click **采集新样本** (collect), select the process or enter its PID, check the version, and describe the task. Keep the startup context, power source and sampling window fixed.
3. Repeat after the update. Use at least five independent readings per version. CPU is normalized across logical processors. Working set is the median of one-second readings. Optional **任务耗时** is an independently timed duration in milliseconds, not an automatic startup measurement.
4. Compare the medians and middle 50% under matching conditions. Blank durations are not zero. Export CSV or a text report. **退出** stops the server. The default database stays under `%LOCALAPPDATA%\VersionPulse`.

Measures a single process, not its children or the full machine. The tool cannot establish causation. Reports contain task labels, timestamps and a local device alias; review them before sharing.

The UI is in Simplified Chinese. The release includes a SHA-256 file. For source builds and tests, see the commands in [README.md](README.md).
