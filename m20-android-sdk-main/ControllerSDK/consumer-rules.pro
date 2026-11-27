# ControllerSDK consumer ProGuard rules
# Keep public API classes and their public members

-keep class com.robotcontroller.ControllerManager { public *; }
-keep class com.robotcontroller.PhysicalKeyBase { public *; }
-keep class com.robotcontroller.RemoteControlBase { public *; }
-keep class com.robotcontroller.data.** { public *; }
-keep class com.robotcontroller.livedata.** { public *; }
