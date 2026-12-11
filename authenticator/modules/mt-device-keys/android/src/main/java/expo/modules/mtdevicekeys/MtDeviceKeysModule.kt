package expo.modules.mtdevicekeys

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.annotation.RequiresApi
import expo.modules.kotlin.exception.CodedException
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.X509EncodedKeySpec
import javax.crypto.KeyAgreement

private const val ANDROID_KEYSTORE = "AndroidKeyStore"

// DER header of a SubjectPublicKeyInfo holding an uncompressed P-256 point (65 bytes follow).
private val P256_SPKI_HEADER = byteArrayOf(
  0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86.toByte(), 0x48, 0xce.toByte(), 0x3d, 0x02, 0x01,
  0x06, 0x08, 0x2a, 0x86.toByte(), 0x48, 0xce.toByte(), 0x3d, 0x03, 0x01, 0x07, 0x03, 0x42, 0x00
)

class KeyNotFoundException(alias: String) :
  CodedException("ERR_KEY_NOT_FOUND", "There is no device key named '$alias' on this phone", null)

class NotSupportedException :
  CodedException("ERR_NOT_SUPPORTED", "Keystore key agreement needs Android 12 or later", null)

class InvalidInputException(message: String) :
  CodedException("ERR_INVALID_INPUT", message, null)

/**
 * The MT Authenticator device key, kept in the Android Keystore (TEE or StrongBox when the phone
 * has one). JavaScript only ever sees the public key, signatures and per-message ECDH results.
 */
class MtDeviceKeysModule : Module() {
  override fun definition() = ModuleDefinition {
    Name("MtDeviceKeys")

    Function("isSupported") {
      Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
    }

    Function("hasKey") { alias: String ->
      keyStore().containsAlias(alias)
    }

    AsyncFunction("generateKey") { alias: String ->
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) throw NotSupportedException()
      generate(alias)
    }

    AsyncFunction("sign") { alias: String, message: String ->
      val signer = Signature.getInstance("SHA256withECDSA")
      signer.initSign(privateKey(alias))
      signer.update(decode(message, "message"))
      // DER-encoded ECDSA signature; the hub accepts DER or raw r||s.
      Base64.encodeToString(signer.sign(), Base64.NO_WRAP)
    }

    AsyncFunction("agree") { alias: String, peerPublicKey: String ->
      val point = decode(peerPublicKey, "peerPublicKey")
      if (point.size != 65 || point[0] != 4.toByte()) {
        throw InvalidInputException("peerPublicKey must be an uncompressed P-256 point")
      }
      val peer = KeyFactory.getInstance(KeyProperties.KEY_ALGORITHM_EC)
        .generatePublic(X509EncodedKeySpec(P256_SPKI_HEADER + point))
      val agreement = KeyAgreement.getInstance("ECDH", ANDROID_KEYSTORE)
      agreement.init(privateKey(alias))
      agreement.doPhase(peer, true)
      Base64.encodeToString(agreement.generateSecret(), Base64.NO_WRAP)
    }

    AsyncFunction("deleteKey") { alias: String ->
      val store = keyStore()
      if (store.containsAlias(alias)) store.deleteEntry(alias)
    }
  }

  @RequiresApi(Build.VERSION_CODES.S)
  private fun generate(alias: String): Map<String, String> {
    val store = keyStore()
    if (store.containsAlias(alias)) store.deleteEntry(alias)

    val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_AGREE_KEY)
      .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
      .setDigests(KeyProperties.DIGEST_SHA256)
      .build()
    val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROID_KEYSTORE)
    generator.initialize(spec)
    val pair = generator.generateKeyPair()

    val publicKey = pair.public as ECPublicKey
    val point = ByteArray(65)
    point[0] = 4
    writeFixed(publicKey.w.affineX, point, 1)
    writeFixed(publicKey.w.affineY, point, 33)

    return mapOf(
      "publicKey" to Base64.encodeToString(point, Base64.NO_WRAP),
      "security" to securityLevel(pair.private)
    )
  }

  @RequiresApi(Build.VERSION_CODES.S)
  private fun securityLevel(key: PrivateKey): String {
    return try {
      val info = KeyFactory.getInstance(key.algorithm, ANDROID_KEYSTORE).getKeySpec(key, KeyInfo::class.java)
      when (info.securityLevel) {
        KeyProperties.SECURITY_LEVEL_STRONGBOX -> "strongbox"
        KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT -> "tee"
        KeyProperties.SECURITY_LEVEL_SOFTWARE -> "keystore-software"
        else -> "keystore"
      }
    } catch (e: Exception) {
      "keystore"
    }
  }

  private fun keyStore(): KeyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }

  private fun privateKey(alias: String): PrivateKey =
    keyStore().getKey(alias, null) as? PrivateKey ?: throw KeyNotFoundException(alias)

  private fun decode(value: String, name: String): ByteArray =
    try {
      Base64.decode(value, Base64.DEFAULT)
    } catch (e: IllegalArgumentException) {
      throw InvalidInputException("$name is not valid base64")
    }

  private fun writeFixed(value: BigInteger, out: ByteArray, offset: Int) {
    val bytes = value.toByteArray()
    val trimmed = if (bytes.size > 32) bytes.copyOfRange(bytes.size - 32, bytes.size) else bytes
    System.arraycopy(trimmed, 0, out, offset + 32 - trimmed.size, trimmed.size)
  }
}
