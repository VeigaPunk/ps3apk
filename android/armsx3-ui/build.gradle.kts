// Minimal standalone shell: one :app module, pure-framework Java, zero runtime dependencies.
// AGP 9.5.3 + Gradle 9.9.4; android.builtInKotlin=false keeps Kotlin stdlib out of the APK.
plugins {
    id("com.android.application") version "9.5.3" apply false
}
