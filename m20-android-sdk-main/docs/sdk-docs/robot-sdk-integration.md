# RobotSDK 集成指南

## 项目定位

**RobotSDK** 是山猫M20 Android 遥控 SDK 的核心组件，负责机器人连接、状态管理与遥控指令发送。它封装了 UDP 通信、协议编解码、机器人基本状态同步和摇杆指令发送，使 App 开发者无需从零搭建与机器人的通信和遥控框架。

本仓库仅提供 RobotSDK 源码，不提供预编译 AAR。开发者可自行从源码编译 AAR 后集成，或以源码 Module 方式引入自己的 App 项目。如需接入实体手柄控制，需额外集成 **ControllerSDK**（详见 [controller-sdk-integration.md](./controller-sdk-integration.md)）。

## 核心能力

- **机器人连接与遥控**：UDP 通信，支持摇杆指令、运动模式切换、姿态控制
- **状态实时获取**：运动模式、电量、姿态、位置、速度等 16 维状态实时推送
- **协议可扩展**：在机器人basic_server协议框架内扩展自定义指令收发，无需修改 SDK 源码
- **上装通信需自行实现**：上装设备（机械臂、云台、传感器等）的通信（Socket、协议编解码等）需根据设备厂家文档自行实现，不通过 RobotSdkManager

## 架构概览

RobotSDK 及其底层依赖的层次结构：

```
Application (SimpleDemo / 你的 App)
    ↓
Business (RobotSDK)
    ↓
Communication (RobotConnectUDP)
    ↓
Protocol (RobotProtocol)
```

- **Protocol 层**：纯 Kotlin 协议编解码库，负责消息帧头、CommandType、JSON 序列化
- **Communication 层**：UDP + JSON 通信实现，提供 `IRobotConnection` 统一接口
- **Business 层**：`RobotSdkManager` 单例封装连接、状态、指令
- **Application 层**：SimpleDemo 示例 App 或你自己的 Android App

## 环境要求

- Android Studio 最新稳定版
- minSdk 21 (Android 5.0)
- Kotlin 1.8+
- 山猫 M20 机器人（同一局域网）

## 获取 SDK 产物

### 方式一：先编译 AAR 再引入（推荐）

从源码编译 RobotSDK Fat AAR，该 AAR 已将底层 `RobotProtocol` 和 `RobotConnectUDP` 的 class 合并到 AAR 内部。集成方**无需**再单独引入这两个模块。

**编译步骤：**

1. 克隆本仓库
2. 执行编译命令：

```bash
./gradlew :RobotSDK:buildSdkAar
```

产物：`RobotSDK/build/outputs/sdk/M20RobotSDK-UDP-1.0.0.aar`

将此 AAR 文件放入你的 App 模块 `libs/` 目录，并在 `build.gradle` 中：

```groovy
dependencies {
    // 引入 libs/ 目录下的 AAR（含 RobotSDK + 内嵌的 RobotProtocol + RobotConnectUDP）
    implementation fileTree(dir: 'libs', include: ['*.jar', '*.aar'])

    // RobotSDK 的外部依赖（AAR 不含以下依赖，需显式声明）
    implementation "org.jetbrains.kotlin:kotlin-stdlib:$kotlin_version"
    implementation 'androidx.lifecycle:lifecycle-livedata-ktx:2.8.7'
    implementation 'androidx.lifecycle:lifecycle-runtime-ktx:2.8.7'
    implementation 'com.google.code.gson:gson:2.10.1'
    implementation 'org.jetbrains.kotlinx:kotlinx-coroutines-core:1.8.1'
    implementation 'org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1'
}
```

> **依赖说明**：`kotlin-stdlib`、`lifecycle`、`gson`、`coroutines` 为 RobotSDK 的运行时依赖，Fat AAR 打包时仅合并了 `RobotProtocol` 和 `RobotConnectUDP` 的 class，上述外部库仍需由集成方自行声明。

### 方式二：以源码 Module 依赖（开发调试推荐）

将 `RobotProtocol`、`RobotConnectUDP`、`RobotSDK` 三个模块作为本地 Module 引入你的项目，适合需要调试 SDK 源码的场景。

在项目的 `settings.gradle` 中：

```groovy
include ':RobotProtocol', ':RobotConnectUDP', ':RobotSDK'
project(':RobotProtocol').projectDir = new File('/path/to/M20_AndroidSDK/RobotProtocol')
project(':RobotConnectUDP').projectDir = new File('/path/to/M20_AndroidSDK/RobotConnectUDP')
project(':RobotSDK').projectDir = new File('/path/to/M20_AndroidSDK/RobotSDK')
```

在 App 模块的 `build.gradle` 中：

```groovy
dependencies {
    implementation project(':RobotSDK')   // 通过 api 传递依赖自动引入 RobotProtocol + RobotConnectUDP

    // 各模块的外部依赖（需显式声明，与方式一相同）
    implementation "org.jetbrains.kotlin:kotlin-stdlib:$kotlin_version"
    implementation 'androidx.lifecycle:lifecycle-livedata-ktx:2.8.7'
    implementation 'androidx.lifecycle:lifecycle-runtime-ktx:2.8.7'
    implementation 'com.google.code.gson:gson:2.10.1'
    implementation 'org.jetbrains.kotlinx:kotlinx-coroutines-core:1.8.1'
    implementation 'org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1'
}
```

> **注意**：`RobotSDK` 通过 `api project` 声明了对 `RobotConnectUDP` 和 `RobotProtocol` 的传递依赖，App 模块只需直接依赖 `:RobotSDK` 即可，无需再单独声明 `:RobotConnectUDP` 和 `:RobotProtocol`。但 `settings.gradle` 中必须同时包含这三个模块，否则 Gradle 无法解析传递依赖。


## 集成步骤

### 1. 初始化

在 `Application.onCreate()` 中完成：

```kotlin
class MyApplication : Application() {
    override fun onCreate() {
        super.onCreate()

        // 创建 UDP 连接实例
        val connection = RobotConnectUDP(
            ip = "10.21.33.103",    // 机器人 IP
            port = 30000            // 机器人端口
        )

        // 初始化 SDK（自动建立连接并启动心跳/摇杆循环）
        RobotSdkManager.init(
            context = this,
            lifecycleScope = lifecycleScope,
            connection = connection,
            robotIp = "10.21.33.103",
            robotPort = 30000
        )
    }
}
```

> 连接状态可通过 `RobotStatesManager.robotConnectStatus` 观察。

### 2. 监听机器人状态

在 Activity/Fragment 中通过 LiveData 观察：

```kotlin
class MainActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val states = RobotSdkManager.robotStatesManager

        states.motionStateLive.observe(this) { state ->
            // 运动姿态：1=站立, 2=关节阻尼（软急停）, 4=趴下, 17=RL控制
        }

        states.gaitStateLive.observe(this) { gait ->
            // 步态：0x1001=基础平地, 0x1003=基础楼梯
        }

        states.batteryStatusLive.observe(this) { batteries ->
            // 电池电量信息列表
        }

        states.motionStatusInfoLive.observe(this) { info ->
            // 运动详情：姿态角、速度、高度等
        }

        states.motorStatusInfoLive.observe(this) { info ->
            // 电机/关节状态
        }

        // 更多状态维度见 API 参考文档
    }
}
```

### 3. 发送控制指令

#### 摇杆遥控（持续发送）

通过设置 `axisDataProvider` 提供轴数据，SDK 每 80ms 自动调用并发送：

```kotlin
RobotSdkManager.axisDataProvider = {
    AxisData(x = 0.5f, y = 0f, z = 0f, yaw = 0.3f, roll = 0f, pitch = 0f)
}
```

`AxisData` 为 6 轴归一化数据（x/y/z/yaw/roll/pitch），取值范围 -1.0 ~ 1.0。

> **注意**：当前基础步态和楼梯步态下，仅 **x（前后）、y（左右）、yaw（旋转）** 三个轴生效，z（升降）、roll（横滚）、pitch（俯仰）暂不支持。

#### 切换运动模式

```kotlin
// 发送起立指令
RobotSdkManager.sendStandUpMsg()

// 发送趴下指令
RobotSdkManager.sendSitDownMsg()

// 进入软急停
RobotSdkManager.sendEnterDampingMode()

// 退出软急停
RobotSdkManager.sendExitDampingMode()

// 切换步态（需在 RL 控制模式 motionState == 17 下）
RobotSdkManager.sendGaitMsg(0x1001)   // 基础平地
RobotSdkManager.sendGaitMsg(0x1003)   // 基础楼梯
```

### 4. 自定义协议扩展

如需通过机器人通信通道发送自定义指令（如控制补光灯），可按以下方式实现：

```kotlin
// 构造消息
val message = RobotProtocol.getMessage(
    type = 1101,
    command = 2,
    items = mapOf("Front" to 1, "Back" to 0)
)

// 发送
RobotSdkManager.sendCustomMessage(message)

// 接收状态（在连接初始化时设置）
RobotSdkManager.onRawResponseListener = { rawJson ->
    // 解析自定义响应，如补光灯状态
}
```

详细见 [robot-sdk-protocol-extension.md](./robot-sdk-protocol-extension.md)。

## 生命周期管理

```kotlin
override fun onResume() {
    super.onResume()
    // 检查连接状态，Socket 异常时自动重建
    RobotSdkManager.checkConnectStates()
}

override fun onPause() {
    super.onPause()
    // 根据业务需要决定是否断开
    // RobotSdkManager.disconnect()
}

override fun onDestroy() {
    super.onDestroy()
    // 释放所有 SDK 资源（连接关闭、协程取消）
    RobotSdkManager.release()
}
```

## 异常处理

```kotlin
// 连接状态监听
RobotStatesManager.robotConnectStatus.observe(this) { connected ->
    if (!connected) {
        Log.e("M20", "连接已断开")
    }
}

// 机器人错误上报
RobotErrorManager.errorListLive.observe(this) { errors ->
    errors.forEach { Log.w("M20", "机器人错误: $it") }
}

// 控制使能检查
if (!RobotStatesManager.controlEnable()) {
    Toast.makeText(this, "当前状态不可控", Toast.LENGTH_SHORT).show()
    return
}
```

更多异常处理见 [robot-sdk-api-reference.md](./robot-sdk-api-reference.md)。

## 注意事项

1. **上装通信独立**：上装设备（机械臂、云台、传感器）的通信（Socket、协议编解码等）需根据设备厂家文档自行实现，不通过 RobotSdkManager。机器人控制协议与上装协议不一定是同一套。
2. **单连接实例**：`RobotSdkManager` 为单例，一个 App 生命周期内通常只维护一个连接。
3. **心跳机制**：SDK 内部自动维护 200ms 心跳，无需手动发送。
4. **指令频率**：摇杆指令建议间隔 80ms，避免过高频率导致网络拥塞。
5. **线程安全**：`onRawResponseListener` 回调在 IO 线程执行，更新 UI 需切换至主线程。

## 开源许可

本项目采用 **Apache License 2.0** 开源。

## 下一步

- 查阅完整 API：[robot-sdk-api-reference.md](./robot-sdk-api-reference.md)
- 基于 SimpleDemo 开发：[simpledemo-guide.md](./simpledemo-guide.md)
- 自定义协议：[robot-sdk-protocol-extension.md](./robot-sdk-protocol-extension.md)
- 如需接入手柄：[controller-sdk-integration.md](./controller-sdk-integration.md)
