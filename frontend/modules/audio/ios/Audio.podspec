Pod::Spec.new do |s|
  s.name           = 'Audio'
  s.version        = '0.0.1-beta5'
  s.summary        = 'Native audio module for Hume EVI voice integration'
  s.description    = 'Provides streaming audio recording and playback with echo cancellation for Hume EVI'
  s.author         = ''
  s.homepage       = 'https://hume.ai'
  s.platforms      = {
    :ios => '16.0'
  }
  s.source         = { git: '' }
  s.static_framework = true

  s.dependency 'ExpoModulesCore'
  s.dependency 'Hume', '0.0.1-beta8'

  s.pod_target_xcconfig = {
    'DEFINES_MODULE' => 'YES',
    'OTHER_SWIFT_FLAGS' => '$(inherited) -D HUME_IOS',
  }

  # Hume SDK gates all iOS types behind #if HUME_IOS
  s.user_target_xcconfig = {
    'OTHER_SWIFT_FLAGS' => '$(inherited) -D HUME_IOS',
  }

  s.source_files = "**/*.{h,m,mm,swift,hpp,cpp}"
end
