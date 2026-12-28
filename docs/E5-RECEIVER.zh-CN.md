# E5 SIP 通话听筒静音（可选实验工具）

适用于 SIP 对端已经有声音、但 E5 本机听筒也同时出声的情况。仅限使用默认状态路径、声卡 0 和下述布尔控件的 E5。不是通话无声修复，不适用于 MU300 或 Pro。工具不随网关自动安装或启动，不启用试验音频，不更改麦克风、PCM、增益或基带。

在 E5 上确认已安装 Python 3（含 fcntl）和 amixer，网关已启动，且没有其他服务管理听筒静音。先只读检查控件：

```sh
/usr/bin/amixer -c 0 cget 'name=Earpiece Function'
/usr/bin/amixer -c 0 cget 'name=Earpiece Mute'
```

确认各自只返回一个 on/off 值后，在设备上以前台方式运行 `python3 tools/e5_receiver.py`（路径相对于源码根目录）。按 Ctrl+C 停止并恢复。不要与其他听筒静音脚本同时运行。

每 350 毫秒检查已发布的本地状态，不查询调制解调器。仅当网关与原生语音快照都指向同一条已接通的通话、Slot 和账号匹配且路由为 receiver 时，才将原先关闭的 Earpiece Mute 打开。接通初期可能短暂出声，不能作为隐私保证。状态失效、路由改变或通话结束时恢复；原本静音则不接管。

强制终止或控件写入失败可能留下静音。重新运行工具会先根据 `/run/e5-sip/receiver-owned` 恢复。若恢复失败，请检查控件和当前通话，不要直接删除标记。工具无法区分持有期间其他程序写入的相同静音值。

离线测试：`python3 -m unittest discover -s tests -p test_e5_receiver.py -v`。使用模拟状态和混音器，不操作设备。
