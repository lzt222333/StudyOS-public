plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Hosted runners create fresh debug keys. Keep the trial install separate from local builds.
val mobilePreview = providers.gradleProperty("studyosPreview").orNull == "true"

val publicTrial = providers.gradleProperty("studyosPublicTrial").orNull == "true"
require(!(mobilePreview && publicTrial)) { "Choose one debug identity" }

android {
    namespace = "com.studyos.android"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.studyos.android.minimal"
        manifestPlaceholders["studyosLabel"] = "学习"
        minSdk = 26
        targetSdk = 36
        versionCode = 2
        versionName = "0.2-minimal"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    if (publicTrial) {
        sourceSets.getByName("debug") {
            manifest.srcFile("src/publicTrial/AndroidManifest.xml")
            res.srcDir("src/publicTrial/res")
        }
    }
    buildTypes {
        debug {
            if (publicTrial) {
                applicationIdSuffix = ".publictrial"
                manifestPlaceholders["studyosLabel"] = "StudyOS 公开试用"
            } else if (mobilePreview) {
                applicationIdSuffix = ".preview02r1"
                manifestPlaceholders["studyosLabel"] = "StudyOS 0.2 R1"
            }
        }
        release { isMinifyEnabled = false }
    }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    buildFeatures { compose = true; buildConfig = true }
    testOptions { unitTests.isReturnDefaultValues = true }
}

androidComponents {
    if (publicTrial) {
        onVariants(selector().withBuildType("debug")) { variant ->
            providers.gradleProperty("trialVersionCode").orNull?.let { raw ->
                val code = raw.toInt()
                require(code in 1..2100000000)
                variant.outputs.forEach { it.versionCode.set(code) }
            }
        }
    }
}

dependencies {
    implementation("androidx.activity:activity-compose:1.12.4")
    implementation("androidx.compose.material3:material3:1.4.0")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.10.0")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.10.0")
    implementation("androidx.core:core-ktx:1.17.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:5.4.0")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
    testImplementation("org.json:json:20240303")
}
