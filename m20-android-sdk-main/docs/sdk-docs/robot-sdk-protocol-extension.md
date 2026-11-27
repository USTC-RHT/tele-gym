# 协议自定义扩展

## 适用场景

当你需要在机器人控制协议框架内扩展新的指令类型，或通过机器人通信通道发送/接收自定义指令时，可使用此机制。它基于 `RobotProtocol.getMessage()` 和 `RobotSdkManager.sendCustomMessage()` 实现，无需修改 SDK 源码。

> **重要提示**：上装设备（机械臂、云台、传感器等）的通信协议与机器人控制协议是独立的。上装设备的 Socket、协议编解码等需根据设备厂家文档自行实现，不通过 RobotSdkManager。本文档介绍的自定义协议扩展仅适用于通过机器人通信通道发送/接收的指令。

## 基本用法

### 发送自定义指令

```kotlin
import com.deeprobotics.robotprotocol.RobotProtocol
import com.deeprobotics.robotprotocol.Message

// 根据新增的机器人协议构造自定义消息
val message: Message = RobotProtocol.getMessage(
    type = 1101,        // 自定义 Type
    command = 2,       // 自定义 Command
    items = mapOf("Front" to 1, "Back" to 0)
)

// 发送
RobotSdkManager.sendCustomMessage(message)
```

### 接收自定义响应

```kotlin
// 设置原始响应监听器
RobotSdkManager.onRawResponseListener = { rawJson ->
    // rawJson 为 JSON 字符串，需自行解析
    // 注意：此回调在 IO 线程执行
}
```

### RawResponse 数据结构

```json
{
  "PatrolDevice": {
    "Type": 1101,
    "Command": 2,
    "Time": "2026-05-29 14:30:00",
    "Items": {
      "Front": 1,
      "Back": 0
    }
  }
}
```

## 设计说明

1. **单例模式限制**：`onRawResponseListener` 为单一回调，设置新的会覆盖旧的。如需处理多类自定义协议，应在回调内部根据 `Type` 和 `Command` 做分发。
2. **回调线程**：`onRawResponseListener` 在 IO 线程执行，更新 UI 需切换至主线程。
3. **不阻塞原则**：回调中不应执行耗时操作，避免阻塞通信线程。
4. **异常隔离**：每个自定义协议的解析逻辑应做好 try-catch，避免一处解析错误影响其他协议。

## 完整示例：补光灯控制

### 发送补光灯开关指令

```kotlin
val message = RobotProtocol.getMessage(
    type = 1101,
    command = 2,
    items = mapOf("Front" to 1, "Back" to 0)
)
RobotSdkManager.sendCustomMessage(message)
```

发送的完整 JSON：

```json
{
  "PatrolDevice": {
    "Type": 1101,
    "Command": 2,
    "Time": "2026-05-29 14:30:00",
    "Items": {
      "Front": 1,
      "Back": 0
    }
  }
}
```

### 接收补光灯状态

补光灯状态通过设备状态报告回传：

```kotlin
RobotSdkManager.onRawResponseListener = { rawJson ->
    try {
        val json = JSONObject(rawJson)
        val patrolDevice = json.getJSONObject("PatrolDevice")
        val type = patrolDevice.getInt("Type")
        val command = patrolDevice.getInt("Command")

        if (type == 1002 && command == 5) {
            val items = patrolDevice.getJSONObject("Items")
            val led = items.getJSONObject("Led")
            val front = led.getInt("Front")
            val back = led.getInt("Back")
            // 更新 UI
            Log.d("M20", "补光灯状态: Front=$front, Back=$back")
        }
    } catch (e: Exception) {
        Log.e("M20", "解析补光灯状态失败", e)
    }
}
```

设备状态报告的 JSON 结构：

```json
{
  "PatrolDevice": {
    "Type": 1002,
    "Command": 5,
    "Time": "2026-05-29 14:30:00",
    "Items": {
      "Led": {
        "Front": 1,
        "Back": 0
      }
    }
  }
}
```

> 注意：`Led` 是一个嵌套的 JSON 对象，不是 JSON 字符串，无需二次解析。

## 同时管理多个自定义协议

当需要同时处理多个自定义协议时，推荐在 `onRawResponseListener` 内部通过 `Type` 和 `Command` 进行分发：

```kotlin
RobotSdkManager.onRawResponseListener = { rawJson ->
    try {
        val json = JSONObject(rawJson)
        val patrolDevice = json.getJSONObject("PatrolDevice")
        val type = patrolDevice.getInt("Type")
        val command = patrolDevice.getInt("Command")

        when (type) {
            1002 -> when (command) {
                5 -> handleDeviceStatus(patrolDevice)
                else -> Log.w("M20", "未知设备状态命令: $command")
            }
            1101 -> when (command) {
                2 -> handleLightControlResponse(patrolDevice)
                else -> Log.w("M20", "未知灯光控制命令: $command")
            }
            else -> Log.w("M20", "未知 Type: $type")
        }
    } catch (e: Exception) {
        Log.e("M20", "原始响应解析异常", e)
    }
}
```

**注意事项**：

1. **单监听限制**：`onRawResponseListener` 只能设置一个。如果有多个模块需要监听，建议在应用层实现统一的事件分发器。
2. **Type + Command 分发**：每个自定义协议应使用唯一的 `(Type, Command)` 组合作为识别标识。
3. **线程安全**：回调在 IO 线程，更新 UI 务必切至主线程。
4. **异常隔离**：每个解析分支独立 try-catch，避免一个协议解析错误影响其他协议。
