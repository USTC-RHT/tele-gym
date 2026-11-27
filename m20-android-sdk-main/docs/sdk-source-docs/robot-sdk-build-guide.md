# RobotSDK 构建指南

本文档面向需要修改 RobotSDK 源码或自行编译 AAR 的开发者。

## 环境要求

- Android Studio 最新稳定版
- JDK 17+
- Android SDK API 33+
- Gradle 8.x

## 导入项目

在 Android Studio 中选择 "Open"，打开项目根目录的 `build.gradle` 文件所在目录，等待 Gradle Sync 完成。

## 模块说明

| 模块 | 类型 | 说明 |
|---|---|---|
| `RobotProtocol` | Java/Kotlin Library | 纯 Kotlin 协议编解码库 |
| `RobotConnectUDP` | Android Library | UDP 通信实现 |
| `RobotSDK` | Android Library | 机器人控制 SDK，依赖 RobotProtocol + RobotConnectUDP |

## 编译 RobotSDK

### 方式一：直接编译 AAR

```bash
./gradlew :RobotSDK:buildSdkAar
```

产物：`RobotSDK/build/outputs/sdk/M20RobotSDK-UDP-1.0.0.aar`

此任务会自动：
1. 编译 `RobotProtocol` 并生成 `buildSdkJar`
2. 编译 `RobotConnectUDP` 并生成 `buildSdkJar`
3. 将上述 jar 中的 class 文件合并到 AAR 的 `classes.jar` 中（Fat AAR）

### 方式二：作为本地 Module 依赖

将 `RobotProtocol`、`RobotConnectUDP`、`RobotSDK` 三个模块作为本地 Module 引入你的项目。

在其他项目的 `settings.gradle` 中：

```groovy
include ':RobotProtocol', ':RobotConnectUDP', ':RobotSDK'
project(':RobotProtocol').projectDir = new File('/path/to/M20_AndroidSDK/RobotProtocol')
project(':RobotConnectUDP').projectDir = new File('/path/to/M20_AndroidSDK/RobotConnectUDP')
project(':RobotSDK').projectDir = new File('/path/to/M20_AndroidSDK/RobotSDK')
```

> **注意**：`settings.gradle` 中必须同时包含这三个模块。`RobotSDK` 通过 `api project` 声明了对 `RobotConnectUDP` 和 `RobotProtocol` 的传递依赖，Gradle 需要能解析到这两个模块才能正确编译。

在 App 模块的 `build.gradle` 中：

```groovy
dependencies {
    implementation project(':RobotSDK')   // 通过 api 传递依赖自动引入 RobotProtocol + RobotConnectUDP

    // RobotSDK 的外部依赖（需显式声明）
    implementation "org.jetbrains.kotlin:kotlin-stdlib:$kotlin_version"
    implementation 'androidx.lifecycle:lifecycle-livedata-ktx:2.8.7'
    implementation 'androidx.lifecycle:lifecycle-runtime-ktx:2.5.1'
    implementation 'com.google.code.gson:gson:2.10.1'
    implementation 'org.jetbrains.kotlinx:kotlinx-coroutines-core:1.8.1'
    implementation 'org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1'
}
```

**各模块依赖关系速查：**

| 模块 | 类型 | 直接依赖 | 外部依赖 |
|---|---|---|---|
| `RobotProtocol` | Java/Kotlin Library | 无 | `kotlin-stdlib`、`gson:2.10.1` |
| `RobotConnectUDP` | Android Library | `RobotProtocol` | `kotlin-stdlib`、`kotlinx-coroutines-core:1.8.1` |
| `RobotSDK` | Android Library | `RobotConnectUDP`(api)、`RobotProtocol`(api) | `kotlin-stdlib`、`lifecycle-livedata-ktx`、`lifecycle-runtime-ktx`、`gson:2.10.1`、`kotlinx-coroutines-core`、`kotlinx-coroutines-android` |

## 版本管理

修改 `gradle.properties` 中的版本号：

```properties
sdkVersion=1.0.0
```

发布时统一替换版本号并打 Tag。

## 常见问题

### Q: 编译时报 `Could not find :RobotConnectUDP:`?

A: 确保 `settings.gradle` 中已包含所有模块：

```groovy
include ':RobotProtocol', ':RobotConnectUDP', ':RobotSDK'
```

### Q: SimpleDemo 编译失败是否影响 SDK 编译？

A: 不影响。RobotSDK 编译不依赖 SimpleDemo。如果 SimpleDemo 编译失败，可以单独编译 RobotSDK：

```bash
./gradlew :RobotSDK:buildSdkAar
```

### Q: 如何清理编译缓存？

```bash
./gradlew clean
```
