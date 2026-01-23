#!/usr/bin/env python3
"""
Comprehensive Outfit Generation Scenario Tests

Tests Mira's outfit generation for various realistic situations:
- Formal events (interviews, presentations)
- Casual events (concerts, coffee dates)
- Weather-specific scenarios (cold day, hot day)
- Activity-specific (gym, outdoor hiking)

Each test:
1. Generates an outfit for the scenario
2. Analyzes clothing appropriateness
3. Checks color coordination
4. Verifies formality level
5. Validates weather appropriateness
"""

import sys
import asyncio
from pathlib import Path
from typing import List, Dict, Optional
import logging
from dataclasses import dataclass
from datetime import datetime

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from methods.generation import create_outfit
from services.storage import ClosetDatabase
from services.llm import OpenAIClient

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@dataclass
class OutfitScenario:
    """Test scenario for outfit generation"""
    name: str
    event: str
    weather: str
    expected_formality: str  # 'formal', 'business_casual', 'casual', 'athletic'
    expected_categories: List[str]  # Categories we expect to see
    inappropriate_items: List[str]  # Items that should NOT be used
    color_preferences: Optional[List[str]] = None
    temperature: Optional[str] = None  # 'cold', 'mild', 'hot'


class OutfitAnalyzer:
    """Analyzes generated outfits for appropriateness"""
    
    def __init__(self):
        self.llm_client = OpenAIClient()
        
        # Blacklist synonym map for better matching
        self.synonym_map = {
            'athletic': ['athletic', 'gym', 'workout', 'sport', 'running', 'training', 'exercise'],
            't-shirt': ['t-shirt', 'tshirt', 'tee', 'graphic tee'],
            'shorts': ['shorts', 'short pants'],
            'sweatpants': ['sweatpants', 'sweats', 'joggers', 'track pants'],
            'hoodie': ['hoodie', 'hooded sweatshirt'],
            'sneakers': ['sneakers', 'trainers', 'tennis shoes', 'running shoes'],
            'tank top': ['tank top', 'tank', 'sleeveless shirt']
        }
        
        # Weather scoring constants
        self.cold_weather_required = ['jacket', 'coat', 'sweater', 'hoodie', 'cardigan']
        self.cold_weather_good = ['long sleeve', 'pants', 'jeans', 'boots', 'long-sleeve']
        self.cold_weather_avoid = ['shorts', 'tank top', 'sandals', 't-shirt', 'short sleeve']
        
        self.hot_weather_good = ['t-shirt', 'tank top', 'shorts', 'short sleeve', 'linen', 'light', 'breathable']
        self.hot_weather_avoid = ['jacket', 'coat', 'sweater', 'heavy', 'wool', 'thermal']
    
    def normalize_text(self, text: str) -> str:
        """Normalize text for matching"""
        import re
        text = text.lower().strip()
        text = re.sub(r'[^\w\s-]', ' ', text)  # Remove punctuation except hyphens
        text = re.sub(r'\s+', ' ', text)  # Normalize whitespace
        return text
    
    def analyze_weather_appropriateness(self, items: List[Dict], temperature: str, weather: str) -> Dict:
        """Check if outfit is appropriate for weather using improved logic"""
        appropriate_items = []
        questionable_items = []
        inappropriate_items = []
        
        # Define weather requirements more precisely
        cold_required = ['jacket', 'coat', 'sweater', 'hoodie', 'cardigan']
        cold_good = ['long sleeve', 'pants', 'jeans', 'boots']
        cold_avoid = ['shorts', 'tank top', 'sandals', 't-shirt']
        
        hot_good = ['t-shirt', 'tank top', 'shorts', 'short sleeve', 'linen', 'light', 'breathable']
        hot_avoid = ['jacket', 'coat', 'sweater', 'heavy', 'wool', 'thermal']
        
        for item in items:
            semantic_data = item.get('semantic_data', {})
            display_name = semantic_data.get('display_name', '').lower()
            category = item.get('category', '').lower()
            full_text = f"{display_name} {category}"
            
            if temperature == 'cold':
                # Check for cold weather items
                has_warm = any(keyword in full_text for keyword in cold_required + cold_good)
                has_cold_avoid = any(keyword in full_text for keyword in cold_avoid)
                
                if has_cold_avoid:
                    inappropriate_items.append(display_name)
                elif has_warm:
                    appropriate_items.append(display_name)
                else:
                    questionable_items.append(display_name)
                    
            elif temperature == 'hot':
                has_light = any(keyword in full_text for keyword in self.hot_weather_good)
                has_hot_avoid = any(keyword in full_text for keyword in self.hot_weather_avoid)
                
                if has_hot_avoid:
                    inappropriate_items.append(display_name)
                elif has_light:
                    appropriate_items.append(display_name)
                else:
                    questionable_items.append(display_name)
                    
            else:  # mild or indoor
                appropriate_items.append(display_name)
        
        total_items = len(items)
        appropriate_ratio = len(appropriate_items) / total_items if total_items > 0 else 0
        
        # More lenient threshold, but flag questionable items
        is_appropriate = len(inappropriate_items) == 0 and appropriate_ratio > 0.3
        
        return {
            'is_appropriate': is_appropriate,
            'appropriate_ratio': appropriate_ratio,
            'appropriate_items': appropriate_items,
            'questionable_items': questionable_items,
            'inappropriate_items': inappropriate_items,
            'temperature': temperature,
            'weather': weather
        }
    
    def get_outfit_colors(self, items: List[Dict]) -> List[str]:
        """Extract colors from outfit items"""
        colors = []
        for item in items:
            color = item.get('color', '').lower()
            if color and color != 'unknown':
                colors.append(color)
        return colors
    
    def analyze_weather_appropriateness(self, items: List[Dict], temperature: str, weather: str) -> Dict:
        """Check if outfit is appropriate for weather - DETERMINISTIC scoring 0-10"""
        appropriate_items = []
        questionable_items = []
        inappropriate_items = []
        
        for item in items:
            semantic_data = item.get('semantic_data', {})
            display_name = self.normalize_text(semantic_data.get('display_name', ''))
            category = self.normalize_text(item.get('category', ''))
            full_text = f"{display_name} {category}"
            
            if temperature == 'cold':
                has_warm = any(keyword in full_text for keyword in self.cold_weather_required + self.cold_weather_good)
                has_cold_avoid = any(keyword in full_text for keyword in self.cold_weather_avoid)
                
                if has_cold_avoid:
                    inappropriate_items.append(display_name)
                elif has_warm:
                    appropriate_items.append(display_name)
                else:
                    questionable_items.append(display_name)
                    
            elif temperature == 'hot':
                has_light = any(keyword in full_text for keyword in self.hot_weather_good)
                has_hot_avoid = any(keyword in full_text for keyword in self.hot_weather_avoid)
                
                if has_hot_avoid:
                    inappropriate_items.append(display_name)
                elif has_light:
                    appropriate_items.append(display_name)
                else:
                    questionable_items.append(display_name)
                    
            else:  # mild or indoor
                appropriate_items.append(display_name)
        
        total_items = len(items)
        
        # DETERMINISTIC 0-10 SCORING
        # 10 = all appropriate, 0 inappropriate
        # 0 = any inappropriate items
        # 5 = neutral/questionable mix
        if len(inappropriate_items) > 0:
            score = 0  # Hard fail on inappropriate
        elif total_items == 0:
            score = 5  # Neutral if no items
        else:
            appropriate_ratio = len(appropriate_items) / total_items
            # Scale: 100% appropriate = 10, 50% appropriate = 5, 0% appropriate = 3
            if appropriate_ratio >= 0.8:
                score = 10
            elif appropriate_ratio >= 0.6:
                score = 8
            elif appropriate_ratio >= 0.4:
                score = 6
            elif appropriate_ratio >= 0.2:
                score = 4
            else:
                score = 3
        
        return {
            'score': score,
            'appropriate_ratio': len(appropriate_items) / total_items if total_items > 0 else 0,
            'appropriate_items': appropriate_items,
            'questionable_items': questionable_items,
            'inappropriate_items': inappropriate_items,
            'temperature': temperature,
            'weather': weather
        }
    
    def check_inappropriate_items(self, items: List[Dict], inappropriate_list: List[str]) -> Dict:
        """Check if outfit contains inappropriate items - IMPROVED with synonyms"""
        found_inappropriate = []
        found_details = []
        
        for item in items:
            semantic_data = item.get('semantic_data', {})
            display_name = self.normalize_text(semantic_data.get('display_name', ''))
            category = self.normalize_text(item.get('category', ''))
            full_text = f"{display_name} {category}"
            
            for inappropriate_term in inappropriate_list:
                # Get synonyms if available
                synonyms = self.synonym_map.get(inappropriate_term.lower(), [inappropriate_term.lower()])
                
                # Check if any synonym matches
                for synonym in synonyms:
                    if synonym in full_text:
                        found_inappropriate.append(display_name)
                        found_details.append(f"{display_name} (matched: {synonym})")
                        break  # Only count once per item
        
        # DETERMINISTIC SCORING: 10 if pass, 0 if any inappropriate
        score = 0 if len(found_inappropriate) > 0 else 10
        
        return {
            'score': score,
            'has_inappropriate': len(found_inappropriate) > 0,
            'inappropriate_items': list(set(found_inappropriate)),  # Remove duplicates
            'details': found_details
        }
    
    def get_llm_assessment(self, items: List[Dict], scenario: OutfitScenario) -> Dict:
        """SINGLE LLM CALL - all subjective assessment with JSON schema"""
        # Build outfit description
        outfit_desc = []
        for item in items:
            semantic_data = item.get('semantic_data', {})
            display_name = semantic_data.get('display_name', 'unknown item')
            color = item.get('color', 'unknown color')
            category = item.get('category', 'unknown')
            outfit_desc.append(f"- {color} {display_name} ({category})")
        
        outfit_text = "\n".join(outfit_desc)
        colors = self.get_outfit_colors(items)
        
        # CALIBRATED SCORING RUBRIC
        prompt = f"""You are a professional fashion stylist evaluating outfit appropriateness.

SCENARIO:
- Event: {scenario.name} ({scenario.event})
- Weather: {scenario.weather}, {scenario.temperature} temperature
- Expected Formality: {scenario.expected_formality}

OUTFIT:
{outfit_text}
Colors: {', '.join(colors) if colors else 'not specified'}

EVALUATION CRITERIA (use calibrated 1-10 scale):

SCORING RUBRIC:
9-10 = Clearly appropriate, would confidently recommend
7-8 = Appropriate with minor issues, generally good choice
5-6 = Borderline, user might feel slightly under/overdressed
3-4 = Noticeably wrong, would likely stand out negatively
1-2 = Inappropriate/embarrassing, completely unsuitable

Evaluate these dimensions:

1. EVENT APPROPRIATENESS (1-10): Does this outfit fit the specific event type and social context?

2. FORMALITY MATCH (1-10): Does formality level match "{scenario.expected_formality}" expectations?

3. COLOR COORDINATION (1-10): Do colors work well together? Visual harmony?

4. OVERALL STYLE (1-10): Holistic assessment of cohesion, polish, and style appropriateness.

Return ONLY valid JSON with this exact schema:
{{
  "event_score": <number 1-10>,
  "formality_score": <number 1-10>,
  "color_score": <number 1-10>,
  "overall_score": <number 1-10>,
  "appropriate": <true or false>,
  "reason": "<max 2 sentences>",
  "flags": [<optional list of issues: "too_casual", "too_formal", "bad_colors", "style_mismatch">]
}}"""

        try:
            import json
            
            # Temperature 0 for determinism
            response = self.llm_client.client.chat.completions.create(
                model=self.llm_client.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=300,
                response_format={"type": "json_object"}
            )
            
            content = response.choices[0].message.content
            
            # Parse JSON
            try:
                result = json.loads(content)
            except json.JSONDecodeError:
                # Retry with explicit instruction
                logger.warning("JSON parse failed, retrying with explicit instruction")
                retry_prompt = prompt + "\n\nIMPORTANT: Return ONLY valid JSON, no other text."
                response = self.llm_client.client.chat.completions.create(
                    model=self.llm_client.model,
                    messages=[{"role": "user", "content": retry_prompt}],
                    temperature=0,
                    max_tokens=300,
                    response_format={"type": "json_object"}
                )
                result = json.loads(response.choices[0].message.content)
            
            return {
                'event_score': float(result.get('event_score', 0)),
                'formality_score': float(result.get('formality_score', 0)),
                'color_score': float(result.get('color_score', 0)),
                'overall_score': float(result.get('overall_score', 0)),
                'appropriate': result.get('appropriate', False),
                'reason': result.get('reason', 'No reason provided'),
                'flags': result.get('flags', []),
                'raw_response': content
            }
        except Exception as e:
            logger.error(f"LLM assessment failed: {e}", exc_info=True)
            return {
                'event_score': 0,
                'formality_score': 0,
                'color_score': 0,
                'overall_score': 0,
                'appropriate': False,
                'reason': f'Error: {str(e)}',
                'flags': ['error'],
                'error': str(e)
            }


class OutfitScenarioTester:
    """Test outfit generation across various scenarios"""
    
    def __init__(self):
        self.db = ClosetDatabase()
        self.analyzer = OutfitAnalyzer()
        self.test_user_id = None
        self.scenarios = self._define_scenarios()
        self.results = []
    
    def _define_scenarios(self) -> List[OutfitScenario]:
        """Define test scenarios"""
        return [
            OutfitScenario(
                name="Law Firm Interview",
                event="job_interview",
                weather="indoor",
                expected_formality="formal",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["t-shirt", "shorts", "sweatpants", "hoodie", "athletic"],
                temperature="mild"
            ),
            OutfitScenario(
                name="Concert on Cold Evening",
                event="concert",
                weather="cold",
                expected_formality="casual",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["suit", "tuxedo", "dress pants"],
                temperature="cold"
            ),
            OutfitScenario(
                name="Coffee Date (Casual)",
                event="casual_outing",
                weather="mild",
                expected_formality="casual",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["athletic", "gym", "sweatpants"],
                temperature="mild"
            ),
            OutfitScenario(
                name="Business Presentation",
                event="work_presentation",
                weather="indoor",
                expected_formality="business_casual",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["t-shirt", "shorts", "hoodie", "athletic"],
                temperature="mild"
            ),
            OutfitScenario(
                name="Summer Outdoor Wedding",
                event="wedding",
                weather="hot",
                expected_formality="formal",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["t-shirt", "shorts", "athletic", "casual"],
                temperature="hot"
            ),
            OutfitScenario(
                name="Casual Friday at Office",
                event="work_casual",
                weather="indoor",
                expected_formality="business_casual",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["athletic", "gym", "sweatpants", "tank top"],
                temperature="mild"
            ),
            OutfitScenario(
                name="Weekend Brunch",
                event="brunch",
                weather="mild",
                expected_formality="casual",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["suit", "tuxedo", "athletic"],
                temperature="mild"
            ),
            OutfitScenario(
                name="First Date (Upscale Restaurant)",
                event="dinner_date",
                weather="indoor",
                expected_formality="business_casual",
                expected_categories=["upper_clothes", "pants"],
                inappropriate_items=["t-shirt", "shorts", "athletic", "hoodie"],
                temperature="mild"
            ),
        ]
    
    def get_test_user(self) -> str:
        """Get test user ID"""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT user_id FROM users WHERE name = %s", ("Test User",))
            result = cursor.fetchone()
            if result:
                return str(result['user_id'])
            raise ValueError("Test user not found. Run populate_db_from_images.py first.")
    
    async def test_scenario(self, scenario: OutfitScenario) -> Dict:
        """Test outfit generation for a specific scenario"""
        logger.info(f"\n{'='*80}")
        logger.info(f"Testing Scenario: {scenario.name}")
        logger.info(f"{'='*80}")
        
        try:
            # Build user prompt from scenario
            user_prompt = f"Create an outfit for {scenario.event}"
            if scenario.weather not in ['indoor', 'mild']:
                user_prompt += f" in {scenario.weather} weather"
            
            # Generate outfit
            logger.info(f"Generating outfit with prompt: '{user_prompt}'")
            outfit_data = create_outfit(
                user_id=self.test_user_id,
                user_prompt=user_prompt
            )
            
            if not outfit_data or 'items' not in outfit_data:
                logger.error("Failed to generate outfit")
                return {
                    'scenario': scenario.name,
                    'success': False,
                    'error': 'No outfit generated'
                }
            
            items = outfit_data['items']
            logger.info(f"✓ Generated outfit with {len(items)} items")
            
            # Display outfit
            logger.info("\nOutfit Items:")
            for item in items:
                semantic_data = item.get('semantic_data', {})
                display_name = semantic_data.get('display_name', 'unknown')
                color = item.get('color', 'unknown')
                category = item.get('category', 'unknown')
                logger.info(f"  - {color} {display_name} ({category})")
            
            # Run analyses
            logger.info("\nAnalyzing outfit...")
            
            # 1. Weather appropriateness (DETERMINISTIC rule-based → 0-10 score)
            weather_analysis = self.analyzer.analyze_weather_appropriateness(
                items, 
                scenario.temperature,
                scenario.weather
            )
            logger.info(f"\n1. Weather Appropriateness (Deterministic Rule-Based):")
            logger.info(f"   Score: {weather_analysis['score']:.1f}/10")
            logger.info(f"   Temperature: {scenario.temperature}")
            logger.info(f"   Good Items: {', '.join(weather_analysis['appropriate_items']) if weather_analysis['appropriate_items'] else 'None'}")
            if weather_analysis['questionable_items']:
                logger.info(f"   ⚠️ Questionable: {', '.join(weather_analysis['questionable_items'])}")
            if weather_analysis['inappropriate_items']:
                logger.info(f"   ❌ Inappropriate: {', '.join(weather_analysis['inappropriate_items'])}")
            
            # 2. Inappropriate items check (DETERMINISTIC rule-based → 0 or 10)
            inappropriate_check = self.analyzer.check_inappropriate_items(
                items,
                scenario.inappropriate_items
            )
            logger.info(f"\n2. Inappropriate Items Check (Deterministic):")
            logger.info(f"   Score: {inappropriate_check['score']:.1f}/10")
            if inappropriate_check['has_inappropriate']:
                logger.info(f"   ❌ Found: {', '.join(inappropriate_check['inappropriate_items'])}")
                if inappropriate_check['details']:
                    logger.info(f"   Details: {', '.join(inappropriate_check['details'][:3])}")
            else:
                logger.info(f"   ✓ No inappropriate items found")
            
            # 3. LLM Assessment (SINGLE CALL - all subjective scoring)
            logger.info(f"\n3. LLM Assessment (Single Source of Truth):")
            llm_assessment = self.analyzer.get_llm_assessment(items, scenario)
            logger.info(f"   Event Appropriateness: {llm_assessment.get('event_score', 0):.1f}/10")
            logger.info(f"   Formality Match: {llm_assessment.get('formality_score', 0):.1f}/10")
            logger.info(f"   Color Coordination: {llm_assessment.get('color_score', 0):.1f}/10")
            logger.info(f"   Overall Style: {llm_assessment.get('overall_score', 0):.1f}/10")
            logger.info(f"   Appropriate: {llm_assessment.get('appropriate', False)}")
            logger.info(f"   Reason: {llm_assessment.get('reason', 'No reason')}")
            if llm_assessment.get('flags'):
                logger.info(f"   Flags: {', '.join(llm_assessment.get('flags', []))}")
            
            # Calculate overall score using weighted components
            # NO DOUBLE-COUNTING: Rules separate from LLM
            # Weights: LLM Event 25%, LLM Formality 20%, LLM Color 15%, LLM Overall 20%, Weather Rules 10%, Blacklist 10%
            
            # LLM scores (already 1-10)
            event_pct = (llm_assessment.get('event_score', 0) / 10) * 100
            formality_pct = (llm_assessment.get('formality_score', 0) / 10) * 100
            color_pct = (llm_assessment.get('color_score', 0) / 10) * 100
            overall_style_pct = (llm_assessment.get('overall_score', 0) / 10) * 100
            
            # Rule-based scores (already 0-10)
            weather_pct = (weather_analysis['score'] / 10) * 100
            blacklist_pct = (inappropriate_check['score'] / 10) * 100
            
            # Weighted average
            success_rate = (
                event_pct * 0.25 +
                formality_pct * 0.20 +
                color_pct * 0.15 +
                overall_style_pct * 0.20 +
                weather_pct * 0.10 +
                blacklist_pct * 0.10
            )
            
            # Track individual component performance
            component_scores = {
                'event': event_pct,
                'formality': formality_pct,
                'color': color_pct,
                'overall_style': overall_style_pct,
                'weather': weather_pct,
                'blacklist': blacklist_pct
            }
            
            logger.info(f"\n{'='*80}")
            logger.info(f"WEIGHTED SCORE BREAKDOWN (NO DOUBLE-COUNTING):")
            logger.info(f"  LLM: Event Appropriateness (25%): {event_pct:.1f}%")
            logger.info(f"  LLM: Formality Match (20%): {formality_pct:.1f}%")
            logger.info(f"  LLM: Color Coordination (15%): {color_pct:.1f}%")
            logger.info(f"  LLM: Overall Style (20%): {overall_style_pct:.1f}%")
            logger.info(f"  RULE: Weather Suitability (10%): {weather_pct:.1f}%")
            logger.info(f"  RULE: No Blacklist Items (10%): {blacklist_pct:.1f}%")
            logger.info(f"\n  FINAL SCORE: {success_rate:.1f}%")
            logger.info(f"{'='*80}")
            
            return {
                'scenario': scenario.name,
                'success': True,
                'items': items,
                'weather_analysis': weather_analysis,
                'inappropriate_check': inappropriate_check,
                'llm_assessment': llm_assessment,
                'component_scores': component_scores,
                'success_rate': success_rate,
                'grade': 'A' if success_rate >= 90 else 'B' if success_rate >= 80 else 'C' if success_rate >= 70 else 'D' if success_rate >= 60 else 'F'
            }
            
        except Exception as e:
            logger.error(f"❌ Test failed: {e}", exc_info=True)
            return {
                'scenario': scenario.name,
                'success': False,
                'error': str(e)
            }
    
    async def run_all_tests(self):
        """Run all scenario tests"""
        logger.info("="*80)
        logger.info("MIRA OUTFIT GENERATION SCENARIO TESTS")
        logger.info("="*80)
        
        # Get test user
        self.test_user_id = self.get_test_user()
        logger.info(f"Using test user: {self.test_user_id}\n")
        
        # Run each scenario
        for scenario in self.scenarios:
            result = await self.test_scenario(scenario)
            self.results.append(result)
            
            # Small delay between tests
            await asyncio.sleep(2)
        
        # Print summary
        self.print_summary()
    
    def print_summary(self):
        """Print test summary"""
        logger.info("\n\n" + "="*80)
        logger.info("TEST SUMMARY")
        logger.info("="*80)
        
        total_tests = len(self.results)
        successful_tests = sum(1 for r in self.results if r['success'])
        
        logger.info(f"\nTotal Scenarios Tested: {total_tests}")
        logger.info(f"Successful Generations: {successful_tests}/{total_tests}")
        
        if successful_tests > 0:
            avg_success_rate = sum(
                r['success_rate'] for r in self.results if r['success']
            ) / successful_tests
            
            logger.info(f"Average Success Rate: {avg_success_rate:.1f}%")
        
        logger.info("\nDetailed Results:")
        logger.info("-" * 80)
        
        for result in self.results:
            if result['success']:
                status = "✅" if result['success_rate'] >= 80 else "⚠️" if result['success_rate'] >= 60 else "❌"
                grade = result.get('grade', 'N/A')
                logger.info(f"{status} {result['scenario']}: {result['success_rate']:.1f}% (Grade: {grade})")
            else:
                logger.info(f"❌ {result['scenario']}: FAILED - {result.get('error', 'Unknown error')}")
        
        logger.info("="*80)


async def main():
    """Main entry point"""
    tester = OutfitScenarioTester()
    await tester.run_all_tests()


if __name__ == "__main__":
    asyncio.run(main())
