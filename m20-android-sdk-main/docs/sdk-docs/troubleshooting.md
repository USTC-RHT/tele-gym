# 故障排查指南

## 连接故障

### 现象：连接超时

| 排查项 | 操作 |
|---|---|
| 网络连通性 | ping 机器人 IP，确认可达 |
| 端口占用 | 检查是否有其他 App 占用了目标端口 |
| 防火墙 | 关闭防火墙或放行 UDP 端口 |
| 机器人状态 | 确认机器人已开机，且 WiFi 模块正常 |

### 现象：频繁重连

| 排查项 | 操作 |
|---|---|
| 网络质量 | 检查 WiFi 信号强度，尝试靠近路由器 |
| 心跳超时 | 检查是否有大量数据阻塞通信线程 |
| IP 冲突 | 确认局域网内无其他设备使用相同 IP |

## 控制故障

### 现象：指令发送正常但机器人不执行

| 排查项 | 操作 |
|---|---|
| 控制使能 | 检查 `RobotStatesManager.controlEnable()` 是否返回 true |
| 运动模式 | 确认当前模式支持目标动作 |
| 错误码 | 查看 `RobotErrorManager.errorListLive` |
| axisData | 打印日志确认 axisData 值在合理范围（-1.0 ~ 1.0） |

### 现象：机器人行为异常（抖动、偏移）

| 排查项 | 操作 |
|---|---|
| 指令频率 | 确认 interval 不是过低（建议 80ms） |
| 数据抖动 | 检查摇杆输入是否有噪声，可增加滤波 |
| 坐标系 | 确认 axisData 各轴映射正确 |

## 手柄故障

### 现象：手柄无响应

| 排查项 | 操作 |
|---|---|
| 兼容性 | 确认手柄为山猫 M20 标配云卓 G20 |
| 初始化 | 确认已调用 `ControllerManager.init(context)` |
| USB 权限 | 检查系统是否弹出了 USB 授权弹窗 |
| 连接状态 | 确认已调用 `ControllerManager.connect()` 且未调用 `disconnect()` |

## 日志诊断

### 开启详细日志

```kotlin
// Application.onCreate()
if (BuildConfig.DEBUG) {
    // 开启 SDK 详细日志
    RobotSdkManager.setLogLevel(LogLevel.DEBUG)
}
```

### 关键日志关键字

| 关键字 | 含义 |
|---|---|
| `Connect success` | 连接成功 |
| `Heartbeat timeout` | 心跳超时，网络不稳定 |
| `Send command` | 指令发送成功 |
| `Command failed` | 指令执行失败 |
| `Controller connected` | 手柄已连接 |
| `Controller disconnected` | 手柄断开 |
| `Error code` | 机器人错误码 |

## 联系支持

如果以上排查无法解决问题，请收集以下信息：

1. App 版本号
2. SDK 版本号
3. 机器人软件版本
4. 完整的日志输出（logcat）
5. 复现步骤

并联系技术支持。
