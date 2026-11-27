# RobotSDK 架构设计

本文档面向需要理解 RobotSDK 内部架构或进行二次开发的开发者，涵盖协议层、通信层、业务层的整体设计与各模块详细说明。

---

## 架构总览

RobotSDK 及其底层依赖采用三层分层架构：

```
┌─────────────────────────────────────────┐
│          Application Layer              │
│      (SimpleDemo / Your App)            │
├─────────────────────────────────────────┤
│           Business Layer                │
│           RobotSDK                      │
├─────────────────────────────────────────┤
│        Communication Layer              │
│      RobotConnectUDP                    │
├─────────────────────────────────────────┤
│          Protocol Layer                 │
│       RobotProtocol                     │
└─────────────────────────────────────────┘
```

### 模块职责

| 层级 | 模块 | 职责 |
|---|---|---|
| Protocol | `RobotProtocol` | 纯 Kotlin 协议编解码库，定义消息帧结构、CommandType 常量、消息工厂 |
| Communication | `RobotConnectUDP` | UDP + JSON 通信实现，管理 DatagramSocket 生命周期，维护心跳 |
| Business | `RobotSDK` | 机器人控制核心，单例入口、状态机、指令发送、Fat AAR 打包 |

### 数据流

**发送指令：**

```
UI / 业务代码
    ↓
RobotSdkManager.axisDataProvider / sendCustomMessage
    ↓
IRobotConnection.send(message)
    ↓
RobotConnectUDP → DatagramSocket → 机器人
```

**接收状态：**

```
机器人 → DatagramSocket
    ↓
RobotConnectUDP 接收线程
    ↓
ProtocolConverter 解析 JSON
    ↓
RobotStatesManager 更新 LiveData
    ↓
UI 观察 LiveData 更新界面
```

### 模块关系

```
SimpleDemo
    └── RobotSDK (api)
        ├── RobotConnectUDP (api)
        │   └── RobotProtocol (api)
        └── RobotProtocol (api)
```

### 设计原则

1. **依赖倒置**：上层依赖接口（`IRobotConnection`、`ProtocolConverter`），下层提供实现
2. **单例管理**：`RobotSdkManager` 为单例，避免多实例冲突
3. **响应式编程**：状态通过 `LiveData` 实时推送，UI 被动更新
4. **线程安全**：通信线程与 UI 线程分离，回调需自行切换线程
5. **Fat AAR**：打包时将底层模块 class 合并，对外暴露单一 AAR

---

## Protocol 层（RobotProtocol）

`RobotProtocol` 是纯 Kotlin 协议编解码库，无 Android 依赖。负责定义消息帧结构、CommandType 常量、以及消息构造工厂。

### 核心类

#### Message

通信消息载体，封装帧头、帧头参数和消息体数据，是协议模块中所有通信数据的基本单位。

```kotlin
class Message(
    val head: Head? = null,        // 消息帧头，包含消息 ID 和协议类型标识
    val headParms: Map<String, Any>? = null,  // 帧头扩展参数（预留，当前未使用）
    val bodyParms: Map<String, Any>? = null,  // 消息体数据，以 Map 形式承载业务字段
    val commandType: CommandType? = null      // 命令类型，由工厂方法自动设置
)
```

发送前需在连接模块中通过扩展函数 `toBytes` 结合协议转换器序列化为字节数组；接收后从字节数组中反序列化得到。`toString()` 方法返回消息的字符串描述，包含帧头和 bodyParms 摘要。

#### Head

通信消息帧头，固定 16 字节长度。由 4 字节帧头标识、2 字节数据体长度（小端序）、2 字节消息 ID（小端序）、1 字节协议类型和 7 字节预留组成。

帧头结构（按字节顺序）：

| 字节偏移 | 字段名 | 长度 | 说明 |
|---|---|---|---|
| 0-3 | HEAD_TAG | 4 bytes | 帧头标识，固定为 `0xEB 0x91 0xEB 0x90` |
| 4-5 | dataSize | 2 bytes | 数据体长度，小端序（低位在前） |
| 6-7 | messageID | 2 bytes | 消息 ID，小端序，线程安全自增 |
| 8 | protocolType | 1 byte | 协议类型（0x00=XML，0x01=JSON） |
| 9-15 | RESERVE | 7 bytes | 预留字节，固定为 0x00 |

核心方法：

- `Head.newHead()`：创建新帧头实例，消息 ID 通过 `AtomicInteger` 线程安全自增，避免并发冲突
- `Head.getFrameDataLengthByHeadFrame(head: ByteArray)`：从帧头字节数组中解析数据体长度，读取第 4、5 字节并按小端序计算
- `head.toByteArray(dataSize, protocolTypeByte)`：将帧头序列化为 16 字节字节数组，用于网络发送

#### CommandType

消息命令类型，用于唯一标识一条业务指令。由 `type`（消息大类）和 `command`（具体命令码）组合而成，共同构成机器狗通信协议中的指令标识。

```kotlin
data class CommandType(val type: Int, val command: Int = 1)
```

可作为 Map 的 key 或在 `when` 表达式中进行精确匹配。`toString()` 返回 `"type-command"` 格式，如 `"2-22"`。

使用示例：

```kotlin
val heartbeat = CommandType(100, 100)      // 心跳
val motionSwitch = CommandType(2, 22)      // 运动姿态切换
val gaitSwitch = CommandType(2, 23)        // 步态切换
```

#### CommandId

机器人通信协议命令 ID 常量集合。每个常量对应一条具体业务指令，按功能域分组。

| 常量 | CommandType | 说明 |
|---|---|---|
| `HEAT_MSG_ID` | (100, 100) | 心跳 |
| `ROBOT_ERROR_STATE_MSG_ID` | (1002, 3) | 查询机器狗异常状态 |
| `ROBOT_MOTION_STATE_MSG_ID` | (1002, 4) | 运动状态上报 |
| `ROBOT_DEVICE_STATE_MSG_ID` | (1002, 5) | 设备状态上报 |
| `ROBOT_BASE_STATE_MSG_ID` | (1002, 6) | 查询机器狗基础状态 |
| `MOTION_MSG_ID` | (2, 22) | 运动姿态切换 |
| `GAIT_MSG_ID` | (2, 23) | 步态切换 |
| `AXIXS_ACTION_MSG_ID` | (2, 21) | 六轴轴指令 |
| `CHARGE_MSG_ID` | (2, 24) | 自主充电指令 |
| `FILL_LIGHT_MSG_ID` | (1101, 2) | 补光灯控制指令 |
| `USE_MODE_MSG_ID` | (1101, 5) | 使用模式切换 |

核心方法：

- `isHighFrequencyCommand(commandType)`：判断指定命令是否为高频发送指令（心跳、轴指令、手柄按键），高频指令在日志中输出级别为 verbose，避免日志刷屏
- `extractCommandTypeFromBody(body)`：从收到的消息体字符串（JSON 或 XML 格式）中提取 `CommandType`。支持两种格式：JSON 的 `"Type":数字,"Command":数字` 匹配，或 XML 的 `<Type>数字</Type><Command>数字</Command>` 匹配。提取失败返回 null

### 消息工厂（RobotProtocol）

`RobotProtocol` 是消息构建的统一入口，所有业务指令均通过其工厂方法构造。

核心方法说明：

- `heartBeatMsg()`：构造心跳消息，用于维持连接活跃，默认 200ms 间隔发送
- `motionMsg(motion)`：构造运动姿态切换消息。`motion` 取值含义：-2=退出软急停，-1=未启动，0=空闲，1=站立，2=关节阻尼（软急停），3=开机阻尼，4=趴下，5=标零，17=RL控制
- `motionJointsDumpingMsg()`：软急停快捷方法，内部委托 `motionMsg(2)`
- `standUpMsg()`：站立指令快捷方法，内部委托 `motionMsg(1)`
- `siteDownMsg()`：趴下指令快捷方法，内部委托 `motionMsg(4)`
- `gaitMsg(gait)`：步态切换消息。开源版本常用值：`0x1001`（基础平地）、`0x1003`（基础楼梯）
- `gaitTypeBasicFlatMsg()` / `gaitTypeBasicStairMsg()`：预设步态快捷方法
- `startChargeMsg()` / `stopChargeMsg()` / `cancelChargeMsg()` / `stopExitChargeMsg()` / `resetChargeMsg()`：充电指令组，Charge 参数含义：1=开始充电，0=退出充电，2=重置，3=取消前往电桩，4=停止退桩
- `fillLightControlMsg(frontLightEnable, backLightEnable)`：补光灯控制，参数为 `Boolean?` 类型，`true`=开，`false`=关，`null`=不控制
- `changeRobotUseModeMsg(useMode)`：使用模式切换，0=手动，1=导航，2=辅助
- `getPhysicalKeyListMsg(keyList, deviceId)`：手柄按键物理值触发下发，用于将手柄按键事件同步给机器人
- `axisActionMsg(x, y, z, yaw, roll, pitch)`：六轴轴指令核心方法。所有轴值范围 -1.0~1.0，不传默认为 0。内部对值做 `between(-1, 1)` 截断和 `newScale(2)` 两位小数四舍五入，确保数据合法性

通用工厂方法：

```kotlin
fun getMessage(command: CommandType, dataMap: Map<String, Any> = emptyMap()): Message
```

所有公开工厂方法均委托此方法。组装标准协议格式：

```json
{
  "PatrolDevice": {
    "Type": command.type,
    "Command": command.command,
    "Time": "yyyy-MM-dd HH:mm:ss",
    "Items": dataMap
  }
}
```

业务层可直接调用此方法构建自定义协议消息，再通过 `RobotSdkManager.sendCustomMessage()` 发送，无需修改 SDK 即可支持新增协议。

### 编解码

- 编码：`Message` → 二进制帧（16 字节头 + JSON 体）。通过 `Message.toBytes(protocolConverter)` 扩展函数实现，先调用 `ProtocolConverter.serialize` 将 `bodyParms` 序列化为 JSON 字节数组，再拼接帧头
- 解码：二进制帧 → `Message`。`UdpConnection` 的接收循环中，先通过 `parseUdpFrame` 拆分帧头和帧体，再调用 `ProtocolConverter.deserialize` 将 JSON 字节数组反序列化为 Map

### 扩展点

如需新增协议字段：

1. 在 `CommandId` 中新增常量
2. 在 `RobotProtocol` 中新增工厂方法，或调用 `getMessage()` 直接构造
3. 更新相关模块的解析逻辑

---

## Communication 层（RobotConnectUDP）

`RobotConnectUDP` 是 UDP + JSON 通信实现，负责管理 `DatagramSocket` 生命周期、维护心跳、以及 JSON 编解码。

### 核心类

#### IRobotConnection 接口

机器人连接统一接口。

```kotlin
interface IRobotConnection {
    val protocolType: ProtocolType                    // 当前使用的协议类型（当前仅支持JSON）
    var onStateChanged: ((Boolean) -> Unit)?          // 连接状态变化回调，true=已连接，false=已断开

    fun isConnected(): Boolean                        // 当前是否处于连接状态（以收到心跳为判定标准）
    fun connect(config: ConnectionConfig, onConnected: (() -> Unit)? = null)  // 建立连接
    fun disconnect()                                   // 主动断开连接
    fun release()                                      // 释放所有资源，调用后不可复用
    fun send(msg: Message, startDelay: Long = 0)      // 异步发送单条消息
    fun sendRepeated(msg, startDelay, timeRate, onBreak)  // 循环发送同一条消息
    fun sendRepeatedDifferent(startDelay, timeRate, getMsg)  // 循环发送动态消息
    fun onHeartbeatReceive()                           // 收到心跳响应时调用
    fun readData(onResponse)                           // 注册数据接收回调
    fun checkConnectStates()                           // 检查连接状态，异常时自动重建
}
```

各方法详细说明：

- `connect(config, onConnected)`：建立连接并开始监听。`config` 包含目标 IP、端口、超时等公共参数。`onConnected` 在 Socket/DatagramSocket 建立完成后回调（此时尚未收到心跳，不代表连接成功）。RobotSDK 中通常在 `init()` 时调用
- `disconnect()`：主动断开连接，关闭 Socket 并标记断开状态
- `release()`：释放所有资源（断开连接 + 取消协程 + 释放守护线程）。调用后实例不可复用，需重新创建
- `send(msg, startDelay)`：异步发送单条消息。`startDelay` 为延迟发送毫秒数，0 表示立即发送。实际发送在 IO 协程中执行，不阻塞主线程
- `sendRepeated(msg, startDelay, timeRate, onBreak)`：循环发送同一条消息，间隔 `timeRate` 毫秒，直到 `release()` 被调用或 `onBreak` 返回 true。用于心跳、持续指令等场景
- `sendRepeatedDifferent(startDelay, timeRate, getMsg)`：循环发送动态消息，每次发送前调用 `getMsg()` 获取最新消息。`getMsg` 返回 null 时跳过本次发送。用于轴指令等需要每次取最新数据的场景
- `onHeartbeatReceive()`：收到心跳响应时调用，标记连接成功并重置 `SocketDaemon` 超时计时器。由 `RobotSdkManager` 在解析到心跳消息后调用
- `readData(onResponse)`：注册数据接收回调，开始监听收到的数据帧。回调参数为 `(ProtocolType, headBytes, bodyString)` 三元组。RobotSDK 中在 `init()` 连接成功后调用，回调内部将数据分发给 `RobotStatesManager.parseResponse()`
- `checkConnectStates()`：检查连接状态。UDP 实现中，检测到 Socket 异常（null/closed/unbound）时自动重建 Socket 并重启接收循环。建议在 `Activity.onResume` 中调用

#### UdpConnection

UDP 连接实现类，核心特性：

1. **心跳判定连接**：收到心跳消息才判定连接成功，未收到心跳时即使 Socket 正常也标记为断开
2. **超时不断 Socket**：`SocketDaemon` 超时只标记连接状态为断开，不关闭 Socket，消息继续正常发送，保证异常恢复后能自动重连
3. **异常自动恢复**：收到心跳后自动恢复连接状态；Socket 异常时才重建 `DatagramSocket`
4. **双 connect 重载**：支持 `connect(ConnectionConfig)`（统一接口，使用构造时注入的 `defaultConverter`）和 `connect(UdpConnectionConfig)`（旧接口，向后兼容）

内部关键机制：

- `SocketDaemon`：连接超时守护，在 `config.connectSuccessTimeOut` 内未收到任何数据则触发超时回调，标记断开。收到数据时重置计时器
- `startReceiveLoop()`：UDP 数据接收循环，在 IO 协程中持续监听。收到数据后先解析帧头帧体，提取 `CommandType`，再通过 `onResponseCallback` 回调给上层
- `parseUdpFrame(frame)`：解析 UDP 数据帧，验证帧头标识 `HEAD_TAG`，读取帧体长度并校验完整性。帧头不匹配或长度不符时返回 null
- `trySendInternal(bytes)` / `doSend(bytes)`：发送消息，无论连接状态如何都尝试发送。即使 SocketDaemon 判定超时断连，消息仍正常发送，保证异常恢复后 UDP 能重连
- `rebuildSocket()`：重建 DatagramSocket，在发送失败或检测到 Socket 异常时调用

### 心跳机制

- 发送间隔：默认 200ms（可在 `RobotSdkManager.init()` 中通过 `heartbeatRate` 参数配置）
- 连接成功判定：通过 `RobotStatesManager.robotConnectStatus` LiveData 观察，`UdpConnection` 收到心跳后标记为已连接
- 超时断开：`SocketDaemon` 在 `connectSuccessTimeOut`（默认 3000ms）内未收到任何数据则标记断开

### 扩展点

如需新增通信方式（如 WebSocket）：

1. 新建模块（如`RobotConnectWebSocket`）
2. 实现 `IRobotConnection` 接口
3. 在 `RobotSdkManager.init()` 时注入新的连接实例

---

## Business 层（RobotSDK）

`RobotSDK` 是机器人控制核心 SDK，封装了连接管理、状态管理和指令发送。对外暴露 `RobotSdkManager` 单例。

### 核心类

#### RobotSdkManager

单例入口类，负责建立并维护与机器人的连接，自动发送心跳和六轴轴指令，将收到的状态数据解析后分发到 `RobotStatesManager`。

```kotlin
object RobotSdkManager {
    var axisDataProvider: (() -> AxisData?)? = null
    var onRawResponseListener: OnRawResponseListener? = null

    fun init(context, lifecycleScope, connection, robotIp, robotPort, heartbeatRate, joystickRate, connectTimeOut)
    fun checkConnectStates()
    fun disconnect()
    fun release()
    fun sendCustomMessage(message)
    fun sendStandUpMsg()
    fun sendSitDownMsg()
    fun sendMotionJointsDumpingMsg()
    fun sendEnterDampingMode()
    fun sendExitDampingMode()
    fun sendGaitMsg(gait)
    fun sendChangeRobotUseModeMsg(mode)
    fun sendStartChargeMsg()
    fun sendStopChargeMsg()
    fun sendCancelChargeMsg()
    fun sendStopExitChargeMsg()
    fun sendResetChargeMsg()
    fun sendFillLightControlMsg(front, back)
}
```

各方法详细说明：

- `init(context, lifecycleScope, connection, robotIp, robotPort, heartbeatRate, joystickRate, connectTimeOut)`：初始化 SDK，建立连接并启动心跳/摇杆指令循环。`robotIp` 默认 `"10.21.33.103"`，`robotPort` 默认 `30000`，`heartbeatRate` 默认 200ms，`joystickRate` 默认 80ms，`connectTimeOut` 默认 3000ms。内部依次完成：设置连接状态回调（断连时重置 `RobotStatesManager`）、建立连接、注册数据接收（先分发给 `onRawResponseListener`，再交给 `RobotStatesManager.parseResponse`）、启动心跳循环（`sendRepeated`）、启动六轴轴指令循环（`sendRepeatedDifferent`，每次从 `axisDataProvider` 取最新值）
- `checkConnectStates()`：检查连接状态，Socket 异常时自动重建。建议在 `Activity.onResume` 中调用
- `disconnect()`：主动断开连接，仅关闭 Socket 不释放资源，可重新连接
- `release()`：释放所有 SDK 资源（关闭连接 + 取消协程 + 清空监听器）。调用后需重新调用 `init()` 才能使用。建议在 `Activity.onDestroy` 中调用
- `sendCustomMessage(message)`：发送自定义协议消息。业务层可通过 `RobotProtocol.getMessage()` 构建任意 `CommandType` 的消息，无需修改 SDK 即可支持新增协议。在 IO 协程中异步发送
- `sendStandUpMsg()`：发送站立指令，内部委托 `RobotProtocol.standUpMsg()`
- `sendSitDownMsg()`：发送趴下指令，内部委托 `RobotProtocol.sitDownMsg()`
- `sendMotionJointsDumpingMsg()`：发送关节阻尼（软急停）指令，内部委托 `RobotProtocol.motionJointsDumpingMsg()`
- `sendEnterDampingMode()`：发送进入软急停指令（motion=2）。进入后机器人所有运动停止，需调用 `sendExitDampingMode()` 解除
- `sendExitDampingMode()`：发送退出软急停指令（motion=-2）
- `sendGaitMsg(gait)`：发送步态切换指令。需在 RL 控制模式下（motionState == 17）调用。常用值：`0x1001`（基础平地）、`0x1003`（基础楼梯）
- `sendChangeRobotUseModeMsg(mode)`：发送使用模式切换指令。0=手动模式，1=导航模式，2=辅助模式
- `sendStartChargeMsg()` / `sendStopChargeMsg()` / `sendCancelChargeMsg()` / `sendStopExitChargeMsg()` / `sendResetChargeMsg()`：充电指令组，对应开始充电、退出充电、取消充电、停止退桩、充电重置
- `sendFillLightControlMsg(front, back)`：发送补光灯控制指令。`front`/`back` 为 `Boolean?` 类型，`true`=开，`false`=关，`null`=不控制

属性说明：

- `axisDataProvider`：六轴轴指令数据提供函数，外部注入。返回值中各轴为 -1.0f~1.0f 的归一化值，不传默认为 0。未设置时不发送轴指令。SDK 每 `joystickRate` 毫秒调用一次取最新值。如使用 ControllerSDK 手柄，映射示例：
  ```kotlin
  RobotSdkManager.axisDataProvider = {
      ControllerManager.joystickDataLive?.value?.let { joy ->
          AxisData(x = joy.leftYNorm, y = -joy.leftXNorm, z = -joy.rightYNorm, yaw = -joy.rightXNorm)
      }
  }
  ```
- `onRawResponseListener`：原始响应数据监听器。SDK 收到机器人每一条响应时，都会提取 type、command 和完整 JSON 字符串，构造 `RawResponse` 后回调。回调发生在 IO 线程，如有 UI 操作请自行切换到主线程。监听器回调优先于 SDK 内置的 `RobotStatesManager.parseResponse` 执行，接入方可完全绕过内置解析，仅通过回调自行解析和维护机器人状态。设置为 null 可移除监听

#### AxisData

六轴轴指令数据模型，由 `RobotSdkManager.axisDataProvider` 返回。所有值均为归一化值，范围 -1.0f~1.0f，不传默认为 0。

| 字段 | 方向 | 正方向说明 |
|---|---|---|
| x | 前后 | 向前为正 |
| y | 左右 | 向左为正 |
| z | 上下 | 向上为正 |
| yaw | 偏航角 | 俯视图逆时针为正 |
| roll | 横滚角 | 前视图逆时针为正 |
| pitch | 俯仰角 | 左侧视图逆时针为正 |

#### RobotStatesManager

机器人状态集中管理器。保存机器人所有上报状态，每个状态都以 `FilterMutableLiveData` 形式对外暴露，Activity/Fragment 直接 `observe` 即可实时更新 UI。状态数据由 `RobotSdkManager` 通过 `parseResponse()` 自动解析填充，无需手动调用。

16 维状态 LiveData：

| LiveData | 类型 | 数据来源与更新时机 |
|---|---|---|
| `robotConnectStatus` | `Boolean` | 由 `UdpConnection.onStateChanged` 回调更新，收到心跳为 true，超时为 false |
| `motionStateLive` | `Int?` | 从 `BasicStatus.MotionState` 解析，值：1=站立，2=关节阻尼（软急停），4=趴下，17=RL控制 |
| `gaitStateLive` | `Int?` | 从 `BasicStatus.Gait` 解析，值：0x1001=平地，0x1003=楼梯 |
| `hardwareEmergencyStopStateLive` | `Int?` | 从 `BasicStatus.HES` 解析，1=急停中，0=正常 |
| `jointDampingMotionStateLive` | `Boolean` | 由 `motionStateLive` 派生（map 转换），值为 `motionState == 2` |
| `errorStatusInfoLive` | `String?` | 从异常状态上报消息中的 `Items` 字段直接取 JSON 字符串 |
| `batteryStatusLive` | `List<BatteryStatusInfo?>?` | 从 `BatteryList`（新协议）或 `BatteryStatus`（旧协议）解析 |
| `motionStatusInfoLive` | `MotionStatusInfo?` | 从 `MotionStatus` JSON 字符串解析（Gson 反序列化） |
| `motorStatusInfoLive` | `MotorStatusInfo?` | 从 `MotorStatus` JSON 字符串解析（Gson 反序列化） |
| `temperatureStateLive` | `DeviceTemperatureInfo?` | 从 `DeviceTemperature` JSON 字符串解析 |
| `fillLightStatusLive` | `LedStatusInfo.FillBean?` | 从 `Led` JSON 字符串解析，仅取 `Fill` 子对象 |
| `powerManagementStatusLive` | `Int?` | 从 `BasicStatus.PowerManagement` 解析，0=常规，1=单电池 |
| `cpuStatusLive` | `CpuStatusInfo?` | 从 `CPU` JSON 字符串解析 |
| `autoChargeStateLive` | `Int?` | 从 `BasicStatus.Charge` 解析，0=空闲，1=前往电桩，2=充电中，3=退出电桩，4=异常，5=在桩未充电 |
| `robotModeStateLive` | `Int?` | 从 `BasicStatus.ControlUsageMode` 解析，0=手动，1=导航，2=辅助 |
| `deviceEnableStatusLive` | `DeviceEnableStatusInfo?` | 从 `DevEnable` JSON 字符串解析 |

核心方法：

- `parseResponse(responseJsonString, onHeartbeatReceive)`：解析机器人返回的状态消息 JSON 字符串。根据消息 Type + Command 分发到对应解析逻辑：运动/设备/基础状态上报调用 `parseRobotState()`，异常状态上报更新 `errorStatusInfoLive`，心跳消息回调 `onHeartbeatReceive`。解析异常自动捕获并记录日志，不会抛到上层
- `resetStates()`：断连后重置所有机器人状态。将各 LiveData 值重置为 null 或初始值。注意：硬急停状态（`hardwareEmergencyStopStateLive`）断连后不清除，用于显示应急恢复中直到重连成功

#### FilterMutableLiveData

自定义 LiveData，相同值不会重复触发通知。在 `postValue` 和 `setValue` 时先与当前值用 `==` 比较，若相等则直接返回，避免相同数据多次触发观察者，减少无效 UI 刷新。

相关类：

- `FilterMediatorLiveData`：去重版 `MediatorLiveData`，作用与 `FilterMutableLiveData` 相同，用于多数据源合并场景
- `FilterMutableLiveData.map(transform)`：Kotlin 风格的映射扩展，将源 LiveData 转换为 `FilterMediatorLiveData`，数据变化时自动应用 `transform` 映射。例如 `RobotStatesManager` 中的 `jointDampingMotionStateLive` 就是通过 `motionStateLive.map { it == 2 }` 派生得到
- `AutoResetMutableLiveData(resetInterval, restValue)`：自动重置版 LiveData，数据变化后经过指定时间自动恢复为默认值。适用场景：需要临时展示某个状态，一段时间后自动清除
- `AutoResetFilterMutableLiveData(resetInterval, restValue)`：同时具备自动重置和去重能力

#### RobotErrorManager

机器人错误码管理（独立单例对象，非 `RobotSdkManager` 属性）。通过观察 `RobotStatesManager.errorStatusInfoLive` 的变化自动触发异常解析。

核心机制：

- 初始化时注册 `errorStatusInfoLive.observeForever`，状态变化时自动调用 `parseErrorStates()`
- `parseErrorStates(errorsJsonString)`：在 IO 协程中异步解析异常 JSON。提取 `ErrorList` 数组，逐个匹配 `RobotErrorCode` 枚举。相同异常码的条目会合并部件信息（`component` 按位或），新异常则加入列表。解析完成后通过 `errorListLive` 发布更新
- `errorListLive`：`LiveData<MutableList<RobotErrorCode>>`，业务层观察此 LiveData 获取异常更新
- `getNextShowError()`：从当前错误级异常中筛选 `show` 为 true 的第一项，业务层通常依次展示异常弹窗
- `resetStates()`：清空内部异常列表并发布空列表，断连后调用避免旧异常残留

扩展函数（对 `List<RobotErrorCode>` 和 `RobotErrorCode` 的增强）：

- `filterWarnList()` / `hasWarn()`：筛选/判断次要告警
- `filterErrorList()` / `hasError()`：筛选/判断错误级异常（重要/紧急/关键告警）
- `filterProtectList()`：筛选关键告警（硬件故障，现场不可恢复）
- `batteryErrorList()` / `autoChargeErrorList()` / `jointErrorList()` / `jointTemperatureErrorList()`：按域筛选
- `RobotErrorCode.isShow()` / `dissmiss()`：判断/标记异常是否需显示弹窗
- `RobotErrorCode.getErrorTitle(context)` / `getErrorContent(context)`：获取异常的本地化标题和描述，支持按错误码查找字符串资源（`error_code_title_XXXX` / `error_code_content_XXXX` 命名约定），支持单部件/多部件不同文案，支持 `%s` 占位符替换为具体关节/电池名称
- `RobotErrorCode.hasComponents(vararg componentIndexs)`：判断异常是否包含指定部件。`component` 按 bit 位存储部件状态，bit0~bit15 对应 16 个关节

### Fat AAR 打包

`buildSdkAar` 任务：

1. 编译 `RobotProtocol` 生成 `buildSdkJar`
2. 编译 `RobotConnectUDP` 生成 `buildSdkJar`
3. 合并 class 文件到 AAR 的 `classes.jar`

产物：`RobotSDK/build/outputs/aar/robot-sdk-release.aar`

### 扩展点

#### 新增状态维度

1. 在 `RobotStatesManager` 中新增 `FilterMutableLiveData`
2. 在 `RobotStatesManager.parseResponse()` 解析逻辑中更新对应字段
3. 更新 API 参考文档

#### 新增指令

1. 在 `CommandId` 中新增常量
2. 在 `RobotProtocol` 中新增工厂方法
3. 在 `RobotSdkManager` 中新增发送方法（可选，也可直接调用 `sendCustomMessage`）
4. 更新 API 参考文档
