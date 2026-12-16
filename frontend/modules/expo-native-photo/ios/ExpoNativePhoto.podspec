require 'json'
package = JSON.parse(File.read(File.join(__dir__, '..', 'package.json')))

Pod::Spec.new do |s|
  s.name           = 'ExpoNativePhoto'
  s.version        = package['version']
  s.summary        = 'Native photo capture using existing AVCaptureSession'
  s.description    = 'Attaches AVCapturePhotoOutput to LiveKit session for artifact-free captures'
  s.homepage       = 'https://github.com/chongmarcus19/eura'
  s.license        = package['license']
  s.authors        = package['author']
  s.platform       = :ios, '15.1'
  s.source         = { path: '.' }
  s.static_framework = true
  s.dependency 'ExpoModulesCore'
  s.source_files   = '**/*.{h,m,swift}'
  s.swift_version  = '5.4'
end
