import CryptoKit
import ExpoModulesCore
import Foundation
import Security

/// The MT Authenticator device key, created in the Secure Enclave (or the keychain on a
/// simulator). JavaScript only ever sees the public key, signatures and per-message ECDH results.
public class MtDeviceKeysModule: Module {
  public func definition() -> ModuleDefinition {
    Name("MtDeviceKeys")

    Function("isSupported") { () -> Bool in
      true
    }

    Function("hasKey") { (alias: String) -> Bool in
      DeviceKeys.find(alias) != nil
    }

    AsyncFunction("generateKey") { (alias: String) -> [String: String] in
      try DeviceKeys.delete(alias)
      return try DeviceKeys.generate(alias)
    }

    AsyncFunction("sign") { (alias: String, message: String) -> String in
      let key = try DeviceKeys.require(alias)
      guard let data = Data(base64Encoded: message) else {
        throw Exception(name: "InvalidInput", description: "message is not valid base64", code: "ERR_INVALID_INPUT")
      }
      var error: Unmanaged<CFError>?
      // DER-encoded ECDSA over SHA-256; the hub accepts DER or raw r||s.
      guard let signature = SecKeyCreateSignature(key, .ecdsaSignatureMessageX962SHA256, data as CFData, &error) as Data? else {
        throw DeviceKeys.failure("sign", error)
      }
      return signature.base64EncodedString()
    }

    AsyncFunction("agree") { (alias: String, peerPublicKey: String) -> String in
      let key = try DeviceKeys.require(alias)
      guard let point = Data(base64Encoded: peerPublicKey), point.count == 65, point.first == 0x04 else {
        throw Exception(name: "InvalidInput", description: "peerPublicKey must be an uncompressed P-256 point", code: "ERR_INVALID_INPUT")
      }
      var error: Unmanaged<CFError>?
      let attributes: [String: Any] = [
        kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
        kSecAttrKeyClass as String: kSecAttrKeyClassPublic,
        kSecAttrKeySizeInBits as String: 256,
      ]
      guard let peer = SecKeyCreateWithData(point as CFData, attributes as CFDictionary, &error) else {
        throw DeviceKeys.failure("read peer key", error)
      }
      // ecdhKeyExchangeStandard returns the raw shared secret (the x-coordinate), which the
      // JavaScript side feeds into HKDF exactly like the hub does.
      guard let secret = SecKeyCopyKeyExchangeResult(key, .ecdhKeyExchangeStandard, peer, [:] as CFDictionary, &error) as Data? else {
        throw DeviceKeys.failure("key agreement", error)
      }
      return secret.base64EncodedString()
    }

    AsyncFunction("deleteKey") { (alias: String) in
      try DeviceKeys.delete(alias)
    }
  }
}

enum DeviceKeys {
  static func tag(_ alias: String) -> Data {
    Data("com.manchestertech.authenticator.device-key.\(alias)".utf8)
  }

  static func generate(_ alias: String) throws -> [String: String] {
    let options: [Bool] = SecureEnclave.isAvailable ? [true, false] : [false]
    var lastError: Unmanaged<CFError>?
    for useEnclave in options {
      var error: Unmanaged<CFError>?
      // Usable after the first unlock so a background push can be acknowledged; never synced or backed up.
      guard let access = SecAccessControlCreateWithFlags(
        kCFAllocatorDefault,
        kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        useEnclave ? .privateKeyUsage : [],
        &error
      ) else {
        lastError = error
        continue
      }
      var attributes: [String: Any] = [
        kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
        kSecAttrKeySizeInBits as String: 256,
        kSecPrivateKeyAttrs as String: [
          kSecAttrIsPermanent as String: true,
          kSecAttrApplicationTag as String: tag(alias),
          kSecAttrAccessControl as String: access,
        ] as [String: Any],
      ]
      if useEnclave {
        attributes[kSecAttrTokenID as String] = kSecAttrTokenIDSecureEnclave
      }
      guard let privateKey = SecKeyCreateRandomKey(attributes as CFDictionary, &error) else {
        lastError = error
        continue
      }
      guard let publicKey = SecKeyCopyPublicKey(privateKey),
            let point = SecKeyCopyExternalRepresentation(publicKey, &error) as Data? else {
        throw failure("export public key", error)
      }
      return [
        "publicKey": point.base64EncodedString(),
        "security": useEnclave ? "secure-enclave" : "keychain",
      ]
    }
    throw failure("create key", lastError)
  }

  static func find(_ alias: String) -> SecKey? {
    let query: [String: Any] = [
      kSecClass as String: kSecClassKey,
      kSecAttrApplicationTag as String: tag(alias),
      kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
      kSecAttrKeyClass as String: kSecAttrKeyClassPrivate,
      kSecReturnRef as String: true,
    ]
    var item: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess, let found = item else {
      return nil
    }
    return (found as! SecKey)
  }

  static func require(_ alias: String) throws -> SecKey {
    guard let key = find(alias) else {
      throw Exception(name: "KeyNotFound", description: "There is no device key named '\(alias)' on this phone", code: "ERR_KEY_NOT_FOUND")
    }
    return key
  }

  static func delete(_ alias: String) throws {
    let query: [String: Any] = [
      kSecClass as String: kSecClassKey,
      kSecAttrApplicationTag as String: tag(alias),
    ]
    let status = SecItemDelete(query as CFDictionary)
    guard status == errSecSuccess || status == errSecItemNotFound else {
      throw Exception(name: "KeychainError", description: "Could not delete the device key (status \(status))", code: "ERR_KEYCHAIN")
    }
  }

  static func failure(_ action: String, _ error: Unmanaged<CFError>?) -> Exception {
    let detail = error.map { String(describing: $0.takeRetainedValue()) } ?? "unknown error"
    return Exception(name: "KeychainError", description: "Could not \(action): \(detail)", code: "ERR_KEYCHAIN")
  }
}
