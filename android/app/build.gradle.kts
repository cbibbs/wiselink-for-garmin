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
        // 29+: other apps can't read the clipboard in the background (pairing code holds the token).
        minSdk = 29
        targetSdk = 36
        versionCode = 6
        versionName = "0.3.0"
    }

    // Published APKs must always be signed with the same key, or Android refuses
    // to update the installed app. CI provides it from repository secrets; local
    // and PR builds produce an unsigned release APK.
    val keystore = System.getenv("RELAY_KEYSTORE_FILE")
    signingConfigs {
        if (keystore != null) {
            create("release") {
                storeFile = file(keystore)
                storeType = "pkcs12"
                storePassword = System.getenv("RELAY_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("RELAY_KEY_ALIAS") ?: "relay"
                keyPassword = System.getenv("RELAY_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (keystore != null) signingConfig = signingConfigs.getByName("release")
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
