import React, { useState } from 'react';
import { View, Text, ScrollView, TouchableOpacity, Pressable, Alert, ActivityIndicator } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useNavigation } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import Animated, { FadeInRight, FadeOutLeft, FadeIn } from 'react-native-reanimated';
import { ChevronRight, ChevronLeft, Sparkles } from 'lucide-react-native';
import { Button } from '../components/ui/Button';
import { Input } from '../components/ui/Input';
import { MiraOrb } from '../components/MiraOrb';
import { RootStackParamList } from '../types/navigation';
import { useAuth } from '../contexts/AuthContext';

type OnboardingNavigationProp = NativeStackNavigationProp<RootStackParamList, 'Onboarding'>;

export function OnboardingScreen() {
  const navigation = useNavigation<OnboardingNavigationProp>();
  const { login, register, isLoading: authLoading, setHasCompletedOnboarding } = useAuth();
  const [currentStep, setCurrentStep] = useState(0);
  const [authMode, setAuthMode] = useState<'welcome' | 'login' | 'register'>('welcome');
  const [authEmail, setAuthEmail] = useState('');
  const [authPassword, setAuthPassword] = useState('');
  const [authName, setAuthName] = useState('');
  const [formData, setFormData] = useState({
    name: '',
    age: '',
    gender: '',
    stylePersonality: [] as string[],
    favoriteColors: [] as string[],
    patterns: [] as string[],
    bodyType: '',
    fitPreference: '',
    occasions: [] as string[],
    budget: '',
    sustainability: '',
    fashionIcons: '',
  });

  const totalSteps = 6;

  const updateFormData = (key: string, value: any) => {
    setFormData((prev) => ({ ...prev, [key]: value }));
  };

  const toggleArrayValue = (key: string, value: string) => {
    const currentArray = formData[key as keyof typeof formData] as string[];
    if (currentArray.includes(value)) {
      updateFormData(key, currentArray.filter((v) => v !== value));
    } else {
      updateFormData(key, [...currentArray, value]);
    }
  };

  const handleLogin = async () => {
    if (!authEmail || !authPassword) {
      Alert.alert('Error', 'Please enter email and password');
      return;
    }
    try {
      await login({ email: authEmail, password: authPassword });
      await setHasCompletedOnboarding(true);
      navigation.replace('Main', { screen: 'Live' });
    } catch (err: any) {
      Alert.alert('Login Failed', err.message || 'Invalid credentials');
    }
  };

  const handleRegister = async () => {
    if (!authEmail || !authPassword || !authName) {
      Alert.alert('Error', 'Please fill in all fields');
      return;
    }
    try {
      await register({ email: authEmail, password: authPassword, name: authName });
      await setHasCompletedOnboarding(true);
      navigation.replace('Main', { screen: 'Live' });
    } catch (err: any) {
      Alert.alert('Registration Failed', err.message || 'Could not create account');
    }
  };

  const handleNext = async () => {
    if (currentStep < totalSteps - 1) {
      setCurrentStep(currentStep + 1);
    } else {
      await setHasCompletedOnboarding(true);
      navigation.replace('Main', { screen: 'Live' });
    }
  };

  const handleBack = () => {
    if (currentStep > 0) {
      setCurrentStep(currentStep - 1);
    }
  };

  const handleSkip = async () => {
    await setHasCompletedOnboarding(true);
    navigation.replace('Main', { screen: 'Live' });
  };

  // Render login form
  if (authMode === 'login') {
    return (
      <View className="flex-1 bg-[#F7F6F3]">
        <SafeAreaView className="flex-1">
          <View className="flex-1 px-6 pt-8">
            <TouchableOpacity onPress={() => setAuthMode('welcome')} className="mb-6">
              <ChevronLeft size={24} color="#0D0D0F" />
            </TouchableOpacity>
            <Text className="text-3xl font-semibold text-[#0D0D0F] mb-2">Welcome back</Text>
            <Text className="text-base text-[#1C1C20]/70 mb-8">Sign in to continue</Text>
            
            <View className="gap-4">
              <View>
                <Text className="text-[#0D0D0F] mb-2 font-medium">Email</Text>
                <Input
                  placeholder="Enter your email"
                  value={authEmail}
                  onChangeText={setAuthEmail}
                  keyboardType="email-address"
                  autoCapitalize="none"
                />
              </View>
              <View>
                <Text className="text-[#0D0D0F] mb-2 font-medium">Password</Text>
                <Input
                  placeholder="Enter your password"
                  value={authPassword}
                  onChangeText={setAuthPassword}
                  secureTextEntry
                />
              </View>
            </View>

            <Button
              onPress={handleLogin}
              className="mt-8 bg-[#A2A7F2] rounded-full h-12"
              disabled={authLoading}
            >
              {authLoading ? (
                <ActivityIndicator color="#F7F6F3" />
              ) : (
                <Text className="text-[#F7F6F3] font-semibold text-base">Sign In</Text>
              )}
            </Button>

            <TouchableOpacity onPress={() => setAuthMode('register')} className="mt-4">
              <Text className="text-center text-[#1C1C20]/70">
                Don't have an account? <Text className="text-[#A2A7F2] font-medium">Sign up</Text>
              </Text>
            </TouchableOpacity>
          </View>
        </SafeAreaView>
      </View>
    );
  }

  // Render register form
  if (authMode === 'register') {
    return (
      <View className="flex-1 bg-[#F7F6F3]">
        <SafeAreaView className="flex-1">
          <View className="flex-1 px-6 pt-8">
            <TouchableOpacity onPress={() => setAuthMode('welcome')} className="mb-6">
              <ChevronLeft size={24} color="#0D0D0F" />
            </TouchableOpacity>
            <Text className="text-3xl font-semibold text-[#0D0D0F] mb-2">Create account</Text>
            <Text className="text-base text-[#1C1C20]/70 mb-8">Join Mira to get started</Text>
            
            <View className="gap-4">
              <View>
                <Text className="text-[#0D0D0F] mb-2 font-medium">Name</Text>
                <Input
                  placeholder="Enter your name"
                  value={authName}
                  onChangeText={setAuthName}
                />
              </View>
              <View>
                <Text className="text-[#0D0D0F] mb-2 font-medium">Email</Text>
                <Input
                  placeholder="Enter your email"
                  value={authEmail}
                  onChangeText={setAuthEmail}
                  keyboardType="email-address"
                  autoCapitalize="none"
                />
              </View>
              <View>
                <Text className="text-[#0D0D0F] mb-2 font-medium">Password</Text>
                <Input
                  placeholder="Create a password"
                  value={authPassword}
                  onChangeText={setAuthPassword}
                  secureTextEntry
                />
              </View>
            </View>

            <Button
              onPress={handleRegister}
              className="mt-8 bg-[#A2A7F2] rounded-full h-12"
              disabled={authLoading}
            >
              {authLoading ? (
                <ActivityIndicator color="#F7F6F3" />
              ) : (
                <Text className="text-[#F7F6F3] font-semibold text-base">Create Account</Text>
              )}
            </Button>

            <TouchableOpacity onPress={() => setAuthMode('login')} className="mt-4">
              <Text className="text-center text-[#1C1C20]/70">
                Already have an account? <Text className="text-[#A2A7F2] font-medium">Sign in</Text>
              </Text>
            </TouchableOpacity>
          </View>
        </SafeAreaView>
      </View>
    );
  }

  const renderStep = () => {
    switch (currentStep) {
      case 0:
        return (
          <View className="flex-1 items-center justify-center px-6">
            <Animated.View entering={FadeIn.duration(800)} className="items-center mb-8">
              <MiraOrb size="lg" state="idle" />
            </Animated.View>
            <Text className="text-4xl font-semibold text-center text-[#0D0D0F] mb-3">
              Welcome to Mira
            </Text>
            <Text className="text-lg text-center text-[#1C1C20] mb-2">
              Your AI fashion stylist
            </Text>
            <Text className="text-base text-center text-[#1C1C20]/70 max-w-sm mb-8">
              Let's get to know you so I can help you look and feel amazing every day.
            </Text>
            
            {/* Auth buttons */}
            <View className="w-full gap-3">
              <Button
                onPress={() => setAuthMode('login')}
                className="bg-[#A2A7F2] rounded-full h-12"
              >
                <Text className="text-[#F7F6F3] font-semibold text-base">Sign In</Text>
              </Button>
              <Button
                onPress={() => setAuthMode('register')}
                className="bg-transparent border-2 border-[#A2A7F2] rounded-full h-12"
              >
                <Text className="text-[#A2A7F2] font-semibold text-base">Create Account</Text>
              </Button>
            </View>
          </View>
        );

      case 1:
        return (
          <ScrollView className="flex-1 px-6 pt-8" showsVerticalScrollIndicator={false}>
            <Text className="text-3xl font-semibold text-[#0D0D0F] mb-2">
              Let's start with the basics
            </Text>
            <Text className="text-base text-[#1C1C20]/70 mb-8">
              Tell me a bit about yourself
            </Text>

            <View className="gap-6">
              <View>
                <Text className="text-[#0D0D0F] mb-2 font-medium">What's your name?</Text>
                <Input
                  placeholder="Enter your name"
                  value={formData.name}
                  onChangeText={(text) => updateFormData('name', text)}
                />
              </View>

              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Age range</Text>
                <View className="flex-row flex-wrap gap-2">
                  {['18-24', '25-34', '35-44', '45-54', '55+'].map((age) => (
                    <TouchableOpacity
                      key={age}
                      onPress={() => updateFormData('age', age)}
                      className={`px-5 py-3 rounded-xl border-2 ${
                        formData.age === age
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium">{age}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>

              <View className="pb-8">
                <Text className="text-[#0D0D0F] mb-3 font-medium">Gender</Text>
                <View className="flex-row flex-wrap gap-2">
                  {['Woman', 'Man', 'Non-binary', 'Prefer not to say'].map((gender) => (
                    <TouchableOpacity
                      key={gender}
                      onPress={() => updateFormData('gender', gender)}
                      className={`px-4 py-3 rounded-xl border-2 ${
                        formData.gender === gender
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium">{gender}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>
            </View>
          </ScrollView>
        );

      case 2:
        const styles = [
          { name: 'Minimalist', emoji: '🤍' },
          { name: 'Bohemian', emoji: '🌸' },
          { name: 'Classic', emoji: '👔' },
          { name: 'Edgy', emoji: '🖤' },
          { name: 'Romantic', emoji: '💕' },
          { name: 'Sporty', emoji: '⚡' },
        ];

        const colors = [
          { name: 'Black', color: '#000000' },
          { name: 'White', color: '#FFFFFF' },
          { name: 'Red', color: '#EF4444' },
          { name: 'Blue', color: '#3B82F6' },
          { name: 'Green', color: '#10B981' },
          { name: 'Pink', color: '#EC4899' },
          { name: 'Purple', color: '#A855F7' },
          { name: 'Yellow', color: '#FBBF24' },
        ];

        const patterns = ['Solid', 'Stripes', 'Florals', 'Geometric', 'Animal Print', 'Polka Dots'];

        return (
          <ScrollView className="flex-1 px-6 pt-8" showsVerticalScrollIndicator={false} contentContainerStyle={{ paddingBottom: 40 }}>
            <Text className="text-3xl font-semibold text-[#0D0D0F] mb-2">
              Tell me what styles speak to you
            </Text>
            <Text className="text-base text-[#1C1C20]/70 mb-6">
              Select all that apply
            </Text>

            <View className="gap-6 pb-8">
              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Style Personality</Text>
                <View className="flex-row flex-wrap gap-2">
                  {styles.map((style) => (
                    <TouchableOpacity
                      key={style.name}
                      onPress={() => toggleArrayValue('stylePersonality', style.name)}
                      className={`w-[48%] p-4 rounded-xl border-2 items-center ${
                        formData.stylePersonality.includes(style.name)
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-2xl mb-1">{style.emoji}</Text>
                      <Text className="text-[#0D0D0F] font-medium">{style.name}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>

              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Favorite Colors</Text>
                <View className="flex-row flex-wrap gap-2">
                  {colors.map((color) => (
                    <TouchableOpacity
                      key={color.name}
                      onPress={() => toggleArrayValue('favoriteColors', color.name)}
                      className="w-[22%]"
                    >
                      <View
                        className="h-14 rounded-xl"
                        style={{
                          backgroundColor: color.color,
                          borderWidth: formData.favoriteColors.includes(color.name) ? 4 : (color.name === 'White' ? 2 : 0),
                          borderColor: formData.favoriteColors.includes(color.name) ? '#A2A7F2' : '#E5E7EB',
                        }}
                      />
                    </TouchableOpacity>
                  ))}
                </View>
              </View>

              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Pattern Preferences</Text>
                <View className="flex-row flex-wrap gap-2">
                  {patterns.map((pattern) => (
                    <TouchableOpacity
                      key={pattern}
                      onPress={() => toggleArrayValue('patterns', pattern)}
                      className={`px-4 py-3 rounded-xl border-2 ${
                        formData.patterns.includes(pattern)
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium">{pattern}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>
            </View>
          </ScrollView>
        );

      case 3:
        const bodyTypes = ['Petite', 'Tall', 'Curvy', 'Athletic', 'Plus Size'];
        const fitPreferences = ['Fitted', 'Relaxed', 'Oversized', 'Mix'];
        const occasions = ['Work', 'Casual', 'Date Night', 'Workout', 'Formal', 'Travel'];

        return (
          <ScrollView className="flex-1 px-6 pt-8" showsVerticalScrollIndicator={false} contentContainerStyle={{ paddingBottom: 40 }}>
            <Text className="text-3xl font-semibold text-[#0D0D0F] mb-2">
              Fit & Lifestyle
            </Text>
            <Text className="text-base text-[#1C1C20]/70 mb-6">
              Help me understand what works for you
            </Text>

            <View className="gap-6 pb-8">
              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Body Type</Text>
                <View className="flex-row flex-wrap gap-2">
                  {bodyTypes.map((type) => (
                    <TouchableOpacity
                      key={type}
                      onPress={() => updateFormData('bodyType', type)}
                      className={`px-5 py-3 rounded-xl border-2 ${
                        formData.bodyType === type
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium">{type}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>

              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Fit Preference</Text>
                <View className="flex-row flex-wrap gap-2">
                  {fitPreferences.map((fit) => (
                    <TouchableOpacity
                      key={fit}
                      onPress={() => updateFormData('fitPreference', fit)}
                      className={`px-5 py-3 rounded-xl border-2 ${
                        formData.fitPreference === fit
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium">{fit}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>

              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Typical Occasions</Text>
                <View className="flex-row flex-wrap gap-2">
                  {occasions.map((occasion) => (
                    <TouchableOpacity
                      key={occasion}
                      onPress={() => toggleArrayValue('occasions', occasion)}
                      className={`px-4 py-3 rounded-xl border-2 ${
                        formData.occasions.includes(occasion)
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium">{occasion}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>
            </View>
          </ScrollView>
        );

      case 4:
        const budgets = ['Budget-Friendly', 'Mid-Range', 'Premium', 'Luxury', 'Mix'];
        const sustainability = ['Very Important', 'Somewhat', 'Not a Priority'];

        return (
          <ScrollView className="flex-1 px-6 pt-8" showsVerticalScrollIndicator={false} contentContainerStyle={{ paddingBottom: 40 }}>
            <Text className="text-3xl font-semibold text-[#0D0D0F] mb-2">
              Values & Preferences
            </Text>
            <Text className="text-base text-[#1C1C20]/70 mb-6">
              What matters most to you?
            </Text>

            <View className="gap-6 pb-8">
              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Budget</Text>
                <View className="flex-row flex-wrap gap-2">
                  {budgets.map((budget) => (
                    <TouchableOpacity
                      key={budget}
                      onPress={() => updateFormData('budget', budget)}
                      className={`px-4 py-3 rounded-xl border-2 ${
                        formData.budget === budget
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium">{budget}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>

              <View>
                <Text className="text-[#0D0D0F] mb-3 font-medium">Sustainability</Text>
                <View className="gap-2">
                  {sustainability.map((option) => (
                    <TouchableOpacity
                      key={option}
                      onPress={() => updateFormData('sustainability', option)}
                      className={`p-4 rounded-xl border-2 ${
                        formData.sustainability === option
                          ? 'border-[#A2A7F2] bg-[#A2A7F2]/10'
                          : 'border-[#E6E5E1]'
                      }`}
                    >
                      <Text className="text-[#0D0D0F] font-medium text-center">{option}</Text>
                    </TouchableOpacity>
                  ))}
                </View>
              </View>

              <View>
                <Text className="text-[#0D0D0F] mb-2 font-medium">
                  Fashion Icons (Optional)
                </Text>
                <Input
                  placeholder="e.g., Zendaya, Harry Styles"
                  value={formData.fashionIcons}
                  onChangeText={(text) => updateFormData('fashionIcons', text)}
                />
              </View>
            </View>
          </ScrollView>
        );

      case 5:
        return (
          <View className="flex-1 items-center justify-center px-6">
            <Animated.View entering={FadeIn.duration(800)} className="items-center mb-8">
              <Sparkles size={80} color="#A2A7F2" />
            </Animated.View>
            <Text className="text-3xl font-semibold text-center text-[#0D0D0F] mb-3">
              Almost there!
            </Text>
            <Text className="text-base text-center text-[#1C1C20]/70 mb-8 max-w-sm">
              To provide personalized styling, Mira needs access to your camera and microphone.
            </Text>
            <View className="gap-3 w-full">
              <View className="p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
                <View className="flex-row items-start gap-3">
                  <Text className="text-2xl">📸</Text>
                  <View className="flex-1">
                    <Text className="text-[#0D0D0F] font-semibold mb-1">Camera</Text>
                    <Text className="text-[#1C1C20]/70">
                      See your outfits in real-time
                    </Text>
                  </View>
                </View>
              </View>
              <View className="p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
                <View className="flex-row items-start gap-3">
                  <Text className="text-2xl">🎤</Text>
                  <View className="flex-1">
                    <Text className="text-[#0D0D0F] font-semibold mb-1">Microphone</Text>
                    <Text className="text-[#1C1C20]/70">
                      Talk to Mira hands-free
                    </Text>
                  </View>
                </View>
              </View>
            </View>
          </View>
        );

      default:
        return null;
    }
  };

  return (
    <View className="flex-1 bg-[#F7F6F3]">
      {/* Progress Bar */}
      <View className="h-1 bg-[#E6E5E1]">
        <Animated.View
          className="h-full bg-[#A2A7F2]"
          style={{
            width: `${((currentStep + 1) / totalSteps) * 100}%`,
          }}
        />
      </View>

      {/* Content */}
      <SafeAreaView className="flex-1">
        <Animated.View
          key={currentStep}
          entering={FadeInRight.duration(300)}
          exiting={FadeOutLeft.duration(300)}
          className="flex-1"
        >
          {renderStep()}
        </Animated.View>

        {/* Navigation - hide on step 0 since we have auth buttons there */}
        {currentStep > 0 && (
        <View className="p-6 border-t border-[#E6E5E1]">
          <View className="flex-row gap-3">
            {currentStep > 0 && (
              <TouchableOpacity
                onPress={handleBack}
                className="w-12 h-12 items-center justify-center rounded-full border-2 border-[#E6E5E1]"
              >
                <ChevronLeft size={24} color="#0D0D0F" />
              </TouchableOpacity>
            )}
            <Button
              onPress={handleNext}
              className="flex-1 bg-[#A2A7F2] rounded-full h-12"
            >
              <View className="flex-row items-center justify-center">
                <Text className="text-[#F7F6F3] font-semibold text-base mr-2">
                  {currentStep === totalSteps - 1 ? 'Enable & Start' : 'Next'}
                </Text>
                <ChevronRight size={20} color="#F7F6F3" />
              </View>
            </Button>
          </View>
          {currentStep < totalSteps - 1 && (
            <TouchableOpacity onPress={handleSkip} className="mt-3">
              <Text className="text-center text-[#1C1C20]/60">
                Skip for now
              </Text>
            </TouchableOpacity>
          )}
        </View>
        )}
      </SafeAreaView>
    </View>
  );
}
