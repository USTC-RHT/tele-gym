plugins {
    alias(libs.plugins.android.application)
}

android {
    namespace = "com.example.m20remoteprobe"
    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId = "com.example.m20remoteprobe"
        minSdk = 26
        targetSdk = 37
        versionCode = 15
        versionName = "1.14-rf-touch"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        release {
            optimization {
                enable = true
                packageScope = setOf("androidx.**", "kotlin.**", "kotlinx.**")
            }
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }
}

dependencies {
    // Local vendor AAR, packaged by this application module.
    implementation(files("../../m20-android-sdk-main/ControllerSDK/libs/rcsdk-v1.9.2.aar"))
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.constraintlayout)
    implementation(libs.androidx.core.ktx)
    implementation(libs.material)
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(libs.androidx.junit)
}
