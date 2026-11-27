# RobotSDK consumer ProGuard rules
# Keep public API classes and their public members

# Core managers
-keep class com.robotstate.RobotSdkManager { public *; }
-keep class com.robotstate.AxisData { *; }
-keep class com.robotstate.state.RobotStatesManager { public *; }
-keep class com.robotstate.error.RobotErrorManager { public *; }

# Error code model and enums
-keep class com.robotstate.error.RobotErrorCode { *; }
-keep class com.robotstate.error.RobotErrorLevel { *; }
-keep class com.robotstate.error.RobotErrorPart { *; }
-keep class com.robotstate.error.RobotErrorPartDetail { *; }
-keep class com.robotstate.error.RobotErrorEnum { *; }

# Extension functions (top-level Kotlin functions compiled to classes)
-keep class com.robotstate.error.RobotErrorManagerKt { public *; }
-keep class com.robotstate.state.RobotStatesExpansionKt { public *; }
-keep class com.robotstate.state.RobotStatesManagerKt { public *; }

# LiveData helpers
-keep class com.robotstate.livedata.** { public *; }

# State data classes (used for Gson deserialization and consumer access)
-keep class com.robotprotocolsdk.state.** { *; }

# Protocol interface (consumers need to implement/use these)
-keep class com.robotprotocolsdk.connection.** { public *; }
-keep class com.robotprotocolsdk.message.** { public *; }
-keep class com.robotprotocolsdk.protocol.ProtocolConverter { public *; }
-keep class com.robotprotocolsdk.RobotProtocol { public *; }
