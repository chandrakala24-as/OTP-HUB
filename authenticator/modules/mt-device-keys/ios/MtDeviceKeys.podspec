Pod::Spec.new do |s|
  s.name           = 'MtDeviceKeys'
  s.version        = '0.1.0'
  s.summary        = 'Hardware-backed P-256 device keys for MT Authenticator'
  s.description    = 'Creates the device key in the Secure Enclave and signs / runs ECDH with it without exporting it.'
  s.author         = 'Manchester Technologies'
  s.homepage       = 'https://docs.expo.dev/modules/'
  s.platforms      = {
    :ios => '16.4'
  }
  s.source         = { git: '' }
  s.static_framework = true

  s.dependency 'ExpoModulesCore'

  s.pod_target_xcconfig = {
    'DEFINES_MODULE' => 'YES',
  }

  s.source_files = "**/*.{h,m,mm,swift,hpp,cpp}"
end
