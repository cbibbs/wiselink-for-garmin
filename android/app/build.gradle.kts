// WiseLink relay: reads Wyze weigh-ins from Health Connect and posts them to
// the WiseLink ingest function (ADR-0008). Kotlin is built into AGP 9.
plugins {
    id("com.android.application")
}

android {
    namespace = "io.github.wiselink.relay"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.wiselink.relay"
        minSdk = 28
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.health.connect:connect-client:1.1.0")
    implementation("androidx.work:work-runtime-ktx:2.12.0")
    implementation("androidx.activity:activity-ktx:1.13.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")
}
