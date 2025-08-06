import os
import json
import re
from openai import OpenAI
from typing import List, Dict

class OpenAIHelper:
    def __init__(self):
        self.client = OpenAI(api_key=os.getenv('OPENAI_API_KEY'))
        self.model = "gpt-4.1"
        self.question_history = []
        self.symptom_analysis_state = {
            'symptoms_to_analyze': [],
            'current_symptom_index': 0,
            'current_question_type': 'when',  # when, where, intensity (3 questions per symptom)
            'analyzed_symptoms': {}
        }

    def _clean_json_response(self, content: str) -> str:
        """Clean the response content by removing markdown code blocks and other formatting."""
        # Remove markdown code blocks
        content = re.sub(r'```(?:json)?\s*(.*?)\s*```', r'\1', content, flags=re.DOTALL)
        # Remove leading/trailing whitespace and newlines
        content = content.strip()
        return content

    def get_symptom_suggestions(self, user_input: str) -> List[str]:
        # Create a comprehensive prompt for symptom matching
        prompt = f"""User input: '{user_input}'
        Provide EXACTLY 10 relevant medical symptoms as suggestions.

        Guidelines:
        1. Ensure direct relevance to the input
        2. Include both exact matches and related symptoms
        3. Use simple, everyday language
        4. Keep descriptions to 2-4 words
        5. List EXACTLY 10 suggestions, no more, no less
        6. Format: "symptom (brief description)"

        Example format for "headache":
        [
            "headache (pain in head)",
            "migraine (severe pulsing headache)",
            "tension headache (tight band feeling)",
            "sinus pain (face pressure)",
            "neck pain (stiff neck)",
            "dizziness (room spinning)",
            "eye strain (tired eyes)",
            "ear pain (throbbing ear)",
            "fever (high temperature)",
            "fatigue (feeling very tired)"
        ]

        Important: 
        - Always return exactly 10 items
        - Ensure first suggestions are most relevant
        - Include common related symptoms
        """

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{
                    "role": "system",
                    "content": "You are a medical symptom suggestion system. Provide relevant symptom suggestions in simple language."
                },
                {
                    "role": "user",
                    "content": prompt
                }],
                temperature=0.3,
                max_tokens=500,  # Ensure enough tokens for 10 suggestions
                presence_penalty=0.3,  # Slightly encourage diverse suggestions
                frequency_penalty=0.3   # Discourage repetition
            )
            
            content = self._clean_json_response(response.choices[0].message.content)
            suggestions = json.loads(content)
            
            # Ensure exactly 10 suggestions
            if len(suggestions) < 10:
                # If we have too few suggestions, add generic related symptoms
                additional_prompt = f"List additional general symptoms that could be related to '{user_input}'"
                additional_response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": additional_prompt}],
                    temperature=0.4
                )
                additional_content = self._clean_json_response(additional_response.choices[0].message.content)
                try:
                    additional_suggestions = json.loads(additional_content)
                    suggestions.extend([s for s in additional_suggestions if s not in suggestions])
                except:
                    # Fallback: add some common symptoms
                    common_symptoms = [
                        "fatigue (feeling very tired)",
                        "fever (elevated temperature)",
                        "pain (general discomfort)",
                        "weakness (reduced strength)",
                        "dizziness (light headed feeling)"
                    ]
                    suggestions.extend([s for s in common_symptoms if s not in suggestions])
            
            # Ensure exactly 10 items
            return suggestions[:10]
            
        except Exception as e:
            print(f"Error in get_symptom_suggestions: {e}")
            # Fallback suggestions
            return [
                f"{user_input} (main symptom)",
                "fever (high temperature)",
                "pain (general discomfort)",
                "fatigue (feeling tired)",
                "headache (head pain)",
                "nausea (feeling sick)",
                "dizziness (light headed)",
                "weakness (reduced strength)",
                "chills (feeling cold)",
                "sweating (excess moisture)"
            ]

    def get_followup_questions(self, data: Dict) -> Dict:
        """
        Generate exactly 3 follow-up questions for every symptom using OPQRST methodology:
        1. When/Duration (Onset & Timing)
        2. Where/Quality (Region & Quality) 
        3. Intensity/Severity (Severity & Impact)
        """
        symptoms = data.get('symptoms', [])
        free_text_symptoms = data.get('freeTextSymptoms', '')
        previous_answers = data.get('detailed_symptoms', {})
        demographics = data.get('demographics', {})
        history = data.get('history', {})
        
        # Initialize symptom analysis state if this is the first call
        if not self.symptom_analysis_state['symptoms_to_analyze']:
            all_symptoms = symptoms.copy()
            if free_text_symptoms:
                all_symptoms.append(f"Patient description: {free_text_symptoms}")
            self.symptom_analysis_state['symptoms_to_analyze'] = all_symptoms
            self.symptom_analysis_state['current_symptom_index'] = 0
            self.symptom_analysis_state['current_question_type'] = 'when'
        
        # Check if we've completed all symptom analysis (3 questions per symptom)
        total_symptoms = len(self.symptom_analysis_state['symptoms_to_analyze'])
        current_index = self.symptom_analysis_state['current_symptom_index']
        
        if current_index >= total_symptoms:
            # All symptoms analyzed with 3 questions each, ask final comprehensive question
            if not any("additional information" in q.lower() for q in self.question_history):
                final_question = {
                    "question": "OPQRST Assessment - Additional Details: Is there any additional information about your symptoms that would help with diagnosis? Consider: What makes symptoms better/worse (Provocation/Palliation), and any other relevant details?",
                    "type": "textarea",
                    "options": [],
                    "placeholder": "Please describe: What triggers or worsens your symptoms? What provides relief? Any medications, activities, positions, or circumstances that affect your symptoms? Any family history or other concerns..."
                }
                self.question_history.append(final_question["question"])
                return {"question": final_question, "completed": False, "final_question": True}
            else:
                return {"question": None, "completed": True}
        
        # Get current symptom and question type (1 of 3 questions)
        current_symptom = self.symptom_analysis_state['symptoms_to_analyze'][current_index]
        question_type = self.symptom_analysis_state['current_question_type']
        
        # Generate the specific OPQRST question (1 of 3 for current symptom)
        question_data = self._generate_three_opqrst_questions(current_symptom, question_type, demographics, history)
        
        # Store the question to avoid repetition
        if question_data.get('question'):
            self.question_history.append(question_data['question'])
        
        # Advance to next question in the 3-question sequence
        self._advance_three_question_state()
        
        return {"question": question_data, "completed": False}

    def _generate_three_opqrst_questions(self, symptom: str, question_type: str, demographics: Dict, history: Dict) -> Dict:
        """
        Generate exactly 3 OPQRST-based questions for each symptom:
        1. WHEN: Onset & Timing - When did it start? Duration?
        2. WHERE: Region & Quality - Where exactly? How does it feel?
        3. INTENSITY: Severity - How severe on scale 1-10?
        """
        
        # Clean symptom name for better question generation
        clean_symptom = symptom.split('(')[0].strip() if '(' in symptom else symptom
        
        if question_type == 'when':
            # Question 1: WHEN - Onset & Timing (Duration)
            return {
                "question": f"WHEN did your {clean_symptom} start? (Onset & Timing)",
                "type": "multiple_choice",
                "options": [
                    "Less than 1 hour ago",
                    "1-6 hours ago",
                    "6-24 hours ago (today)", 
                    "1-3 days ago",
                    "3-7 days ago (this week)",
                    "1-4 weeks ago (this month)",
                    "More than 1 month ago",
                    "Comes and goes (intermittent)",
                    "Don't remember exactly"
                ],
                "help_text": "OPQRST - Onset: When did the symptom start? Timing: Is it constant or does it come and go? How long does it last?"
            }
            
        elif question_type == 'where':
            # Question 2: WHERE - Region & Quality (Location and character)
            if any(word in clean_symptom.lower() for word in ['pain', 'ache', 'hurt', 'sore', 'discomfort']):
                return {
                    "question": f"WHERE exactly is your {clean_symptom} and how would you describe its QUALITY?",
                    "type": "multiple_choice", 
                    "options": [
                        "Sharp/stabbing pain in one spot",
                        "Dull/aching pain that spreads",
                        "Burning sensation", 
                        "Throbbing/pulsing pain",
                        "Cramping or squeezing feeling",
                        "Pressure sensation",
                        "Shooting pain that radiates",
                        "General discomfort, hard to pinpoint",
                        "Other type of pain/discomfort"
                    ],
                    "help_text": "OPQRST - Region: Where exactly is the symptom, and does it spread anywhere? Quality: How would you describe the symptom (sharp, dull, burning, pressure)?"
                }
            else:
                return {
                    "question": f"WHERE exactly do you feel the {clean_symptom}? (Location & Spread)",
                    "type": "multiple_choice",
                    "options": [
                        "One specific location only",
                        "Spreads to other nearby areas", 
                        "All over/generalized feeling",
                        "Moves around different locations",
                        "Right side of body only",
                        "Left side of body only",
                        "Both sides equally", 
                        "Affects entire body/system",
                        "Hard to pinpoint exact location"
                    ],
                    "help_text": "OPQRST - Region: Where exactly is the symptom, and does it spread anywhere?"
                }
                
        elif question_type == 'intensity':
            # Question 3: INTENSITY - Severity (1-10 scale)
            return {
                "question": f"What is the INTENSITY/SEVERITY of your {clean_symptom}? (Rate 1-10)",
                "type": "slider",
                "options": [],
                "min": 1,
                "max": 10,
                "step": 1,
                "labels": {
                    "1": "Very mild - barely noticeable",
                    "3": "Mild - noticeable but not bothersome", 
                    "5": "Moderate - somewhat bothersome",
                    "7": "Severe - quite bothersome",
                    "10": "Extremely severe - unbearable"
                },
                "help_text": "OPQRST - Severity: On a scale of 1 to 10, how severe is it? Consider how much it affects your daily activities."
            }
        
        # Fallback question (should not occur with 3-question structure)
        return {
            "question": f"Can you tell me more about your {clean_symptom}?",
            "type": "text", 
            "options": [],
            "help_text": "Please provide any additional details about this symptom."
        }

    def _advance_three_question_state(self):
        """Advance to the next question in the 3-question OPQRST sequence"""
        if self.symptom_analysis_state['current_question_type'] == 'when':
            self.symptom_analysis_state['current_question_type'] = 'where'
        elif self.symptom_analysis_state['current_question_type'] == 'where':
            self.symptom_analysis_state['current_question_type'] = 'intensity'
        else:  # intensity completed - move to next symptom
            # Move to next symptom and reset to first question
            self.symptom_analysis_state['current_symptom_index'] += 1
            self.symptom_analysis_state['current_question_type'] = 'when'

    def analyze_symptoms(self, data: Dict) -> Dict:
        demographics = data.get('demographics', {})
        history = data.get('history', {})
        symptoms = data.get('symptoms', [])
        detailed_symptoms = data.get('detailed_symptoms', {})
        free_text = data.get('freeTextSymptoms', '')
        regions = data.get('regions', [])
        
        # Enhanced analysis prompt with comprehensive OPQRST framework
        prompt = f"""You are a world-class diagnostic physician conducting comprehensive medical analysis using the complete OPQRST framework.

PATIENT PROFILE:
- Demographics: Age {demographics.get('age', 'unknown')}, Gender: {demographics.get('gender', 'unknown')}
- Geographic Regions: {', '.join(regions)}
- Medical History: {json.dumps(history)}
- Primary Symptoms: {', '.join(symptoms)}
- Patient Description: {free_text}
- Detailed OPQRST Analysis: {json.dumps(detailed_symptoms)}

COMPREHENSIVE OPQRST ASSESSMENT:

Onset: When did the symptom start?
- Timing and pattern of symptom development
- Sudden vs gradual onset
- Relationship to activities or events

Provocation/Palliation: What makes it better or worse?  
- Aggravating factors (activities, positions, foods, stress)
- Relieving factors (rest, medications, positions)
- Response to previous treatments

Quality: How would you describe the symptom (sharp, dull, burning, pressure)?
- Character and nature of symptoms
- Specific descriptors (stabbing, cramping, throbbing)
- Changes in quality over time

Region/Radiation: Where exactly is the symptom, and does it spread anywhere?
- Primary location of symptoms
- Areas of radiation or referral
- Anatomical distribution patterns

Severity: On a scale of 1 to 10, how severe is it?
- Intensity and functional impact
- Effect on daily activities
- Comparison to previous episodes

Timing: Is it constant or does it come and go? How long does it last?
- Duration and frequency patterns
- Temporal relationships
- Progression over time

ANALYSIS REQUIREMENTS:
1. Apply systematic differential diagnosis using OPQRST findings
2. Consider epidemiology, risk factors, and demographics  
3. Prioritize based on urgency, probability, and OPQRST patterns
4. Use evidence-based medicine principles
5. Account for all OPQRST components in diagnostic reasoning

Provide analysis in this EXACT JSON format:
{{
    "conditions": [
        {{
            "name": "Primary Condition Name",
            "explanation": "Detailed clinical reasoning incorporating complete OPQRST findings, demographics, and risk factors. Explain how each OPQRST component supports this diagnosis.",
            "confidence": 85,
            "opqrst_support": "Specific analysis of how Onset, Provocation/Palliation, Quality, Region/Radiation, Severity, and Timing findings support this diagnosis"
        }}
    ],
    "tests": [
        {{
            "name": "Specific Test Name",
            "explanation": "Clinical rationale based on OPQRST findings and differential diagnosis requirements",
            "priority": "emergency/high/medium/low",
            "confidence": 90
        }}
    ],
    "urgency": "emergency/urgent/routine",
    "red_flags": ["List any concerning OPQRST features that suggest urgent evaluation"],
    "opqrst_summary": "Summary of key OPQRST findings that guided the diagnostic process"
}}

DIAGNOSTIC CRITERIA:
- Emergency: Life-threatening conditions requiring immediate intervention
- Urgent: Serious conditions requiring evaluation within hours
- Routine: Stable conditions that can be evaluated within days

Focus on clinical excellence, patient safety, and comprehensive OPQRST-based systematic reasoning."""
        
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{
                    "role": "system",
                    "content": "You are a world-class diagnostic physician with expertise in comprehensive OPQRST symptom analysis and systematic clinical reasoning. Every symptom requires thorough OPQRST evaluation: Onset, Provocation/Palliation, Quality, Region/Radiation, Severity, and Timing. Provide thorough, accurate medical analysis based on complete OPQRST assessment."
                }, {
                    "role": "user", 
                    "content": prompt
                }],
                temperature=0.1,  # Very low temperature for consistent medical reasoning
                max_tokens=1500
            )
            content = self._clean_json_response(response.choices[0].message.content)
            result = json.loads(content)
            
            # Validate the response format
            required_keys = ['conditions', 'tests', 'urgency']
            if not all(key in result for key in required_keys):
                raise KeyError("Missing required keys in response")
            
            # Add optional keys if not present
            if 'red_flags' not in result:
                result['red_flags'] = []
            if 'opqrst_summary' not in result:
                result['opqrst_summary'] = 'Complete OPQRST evaluation completed for comprehensive assessment'
            
            return result
            
        except (json.JSONDecodeError, KeyError) as e:
            print(f"Error parsing analysis: {e}")
            return {
                'conditions': [{
                    'name': 'Comprehensive Clinical Assessment Required',
                    'explanation': 'The symptoms described require professional medical evaluation for accurate diagnosis using complete OPQRST analysis (Onset, Provocation/Palliation, Quality, Region/Radiation, Severity, Timing).',
                    'confidence': 95,
                    'opqrst_support': 'Complete OPQRST evaluation needed: Onset timing, Provocation/Palliation factors, Quality description, Region/Radiation patterns, Severity assessment, and Timing characteristics'
                }],
                'tests': [{
                    'name': 'Comprehensive Medical Evaluation with OPQRST Assessment',
                    'explanation': 'Complete history using OPQRST framework, physical examination, and appropriate diagnostic testing by a qualified healthcare provider.',
                    'priority': 'high',
                    'confidence': 98
                }],
                'urgency': 'urgent',
                'red_flags': ['Incomplete OPQRST symptom evaluation required'],
                'opqrst_summary': 'Professional OPQRST assessment needed for accurate diagnosis'
            }

    def reset_questions(self):
        """Reset the question history and symptom analysis state when starting a new symptom check"""
        self.question_history = []
        self.symptom_analysis_state = {
            'symptoms_to_analyze': [],
            'current_symptom_index': 0,
            'current_question_type': 'when',  # Start with 'when' for each symptom
            'analyzed_symptoms': {}
        }