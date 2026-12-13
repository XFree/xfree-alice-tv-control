plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.bluehome.alicecameras"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.bluehome.alicecameras"
        minSdk = 24
        targetSdk = 34
        versionCode = 6
        versionName = "0.6.0"
    }

    val ksFile = file("release.keystore")
    signingConfigs {
        create("release") {
            if (ksFile.exists()) {
                storeFile = ksFile
                storePassword = System.getenv("KEYSTORE_PASS") ?: "bluehome123"
                keyAlias = "alicecameras"
                keyPassword = System.getenv("KEYSTORE_PASS") ?: "bluehome123"
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            if (ksFile.exists()) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
}
