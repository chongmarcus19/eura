"""
Integration tests for wardrobe integration API endpoints.

Tests the FastAPI endpoints with auth, feature flags, and error handling.
"""

import pytest
import sys
from pathlib import Path
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))


@pytest.fixture
def mock_db():
    """Mock database with test data."""
    db = Mock()
    
    # Mock items
    test_items = [
        {
            'item_id': 'item-top-1',
            'user_id': 'test-user',
            'category': 'top',
            'color': 'navy',
            'semantic_data': {
                'formality': 6,
                'vibes': ['polished', 'classic'],
                'tone': 'cool',
                'pattern': 'solid'
            }
        },
        {
            'item_id': 'item-pants-1',
            'user_id': 'test-user',
            'category': 'pants',
            'color': 'gray',
            'semantic_data': {
                'formality': 7,
                'vibes': ['professional', 'classic'],
                'tone': 'cool',
                'pattern': 'solid'
            }
        }
    ]
    
    db.get_item = Mock(return_value=test_items[0])
    db.get_items_by_category = Mock(return_value=[test_items[1]])
    db.get_user_items = Mock(return_value=test_items)
    db.get_item_outfit_counts = Mock(return_value=[
        {**item, 'outfit_count': 0} for item in test_items
    ])
    
    return db


@pytest.fixture
def test_app(mock_db):
    """Create test FastAPI app with mocked dependencies."""
    from api.main import app
    from api.routes import closet as closet_module
    from api.auth import get_current_user
    
    # Mock the database
    closet_module.db = mock_db
    
    # Mock auth to return test user
    def mock_get_current_user():
        return {"user_id": "test-user", "sub": "test-user"}
    
    # Override dependency directly on the app
    app.dependency_overrides[get_current_user] = mock_get_current_user
    
    yield app
    
    # Restore
    app.dependency_overrides.clear()


@pytest.fixture
def client(test_app):
    """FastAPI test client."""
    return TestClient(test_app)


class TestIntegrationScoreEndpoint:
    """Test POST /closet/integration-score endpoint."""
    
    def test_score_existing_item(self, client):
        """Test scoring an existing closet item."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.post(
                "/closet/integration-score",
                json={"itemId": "item-top-1", "targetOutfitCount": 5}
            )
        
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert "integrationScore" in data["data"]
        assert "viableOutfitCount" in data["data"]
        assert "verdict" in data["data"]
    
    def test_score_hypothetical_item(self, client):
        """Test scoring a hypothetical item (shopping scenario)."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.post(
                "/closet/integration-score",
                json={
                    "hypotheticalItem": {
                        "category": "top",
                        "color": "white",
                        "formality": 6,
                        "vibes": ["classic", "polished"],
                        "tone": "cool"
                    },
                    "targetOutfitCount": 5
                }
            )
        
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["data"]["integrationScore"] >= 0.0
        assert data["data"]["integrationScore"] <= 1.0
    
    def test_missing_both_item_and_hypothetical(self, client):
        """Test error when neither itemId nor hypotheticalItem provided."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.post(
                "/closet/integration-score",
                json={"targetOutfitCount": 5}
            )
        
        assert response.status_code == 400
        data = response.json()
        # API uses custom error format: {"success": False, "error": "..."}
        assert data.get("success") is False
        assert "itemId" in data.get("error", "") or "hypothetical" in data.get("error", "")
    
    def test_feature_flag_disabled(self, client):
        """Test endpoint returns 404 when feature flag disabled."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'false'}):
            response = client.post(
                "/closet/integration-score",
                json={"itemId": "item-top-1"}
            )
        
        assert response.status_code == 404
        data = response.json()
        assert data.get("success") is False
        assert "not enabled" in data.get("error", "").lower()
    
    def test_item_not_found(self, client, mock_db):
        """Test error when item doesn't exist."""
        mock_db.get_item = Mock(return_value=None)
        
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.post(
                "/closet/integration-score",
                json={"itemId": "nonexistent-item"}
            )
        
        assert response.status_code == 404
        data = response.json()
        assert data.get("success") is False
        assert "not found" in data.get("error", "").lower()


class TestOrphansEndpoint:
    """Test GET /closet/orphans endpoint."""
    
    def test_detect_orphans_default(self, client):
        """Test orphan detection with default params."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.get("/closet/orphans")
        
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert "orphanCount" in data["data"]
        assert "totalItems" in data["data"]
        assert "orphanPercentage" in data["data"]
        assert "healthVerdict" in data["data"]
        assert "orphans" in data["data"]
    
    def test_orphans_with_rescue_suggestions(self, client):
        """Test orphan detection with rescue suggestions enabled."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.get("/closet/orphans?includeRescue=true")
        
        assert response.status_code == 200
        data = response.json()
        
        # Check rescue outfits are present
        if data["data"]["orphanCount"] > 0:
            orphan = data["data"]["orphans"][0]
            assert "rescueOutfits" in orphan
    
    def test_orphans_without_rescue(self, client):
        """Test orphan detection without rescue suggestions."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.get("/closet/orphans?includeRescue=false")
        
        assert response.status_code == 200
        data = response.json()
        
        # Rescue outfits should be empty lists
        if data["data"]["orphanCount"] > 0:
            orphan = data["data"]["orphans"][0]
            assert orphan.get("rescueOutfits", []) == []
    
    def test_orphans_custom_threshold(self, client):
        """Test orphan detection with custom threshold."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.get("/closet/orphans?threshold=3")
        
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        
        # All orphans should have outfit_count < 3
        for orphan in data["data"]["orphans"]:
            assert orphan["outfitCount"] < 3
    
    def test_orphans_feature_flag_disabled(self, client):
        """Test orphans endpoint returns 404 when feature disabled."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'false'}):
            response = client.get("/closet/orphans")
        
        assert response.status_code == 404


class TestEnrichedGapsEndpoint:
    """Test GET /closet/gaps/enriched endpoint."""
    
    def test_enriched_gaps(self, client, mock_db):
        """Test gap enrichment with outfit unlock projections."""
        # Mock gap analyzer to return sample gaps
        mock_gap_report = {
            "overallScore": 75,
            "summary": "Your closet is solid",
            "gaps": [
                {
                    "type": "subcategory",
                    "category": "pants",
                    "subcategory": "formal",
                    "severity": "high",
                    "description": "Need formal pants",
                    "recommendations": ["navy dress pants"],
                    "impact": "Missing formal options",
                    "priorityScore": 85
                }
            ],
            "strengths": ["Good variety"],
            "nextPurchases": []
        }
        
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            # Since methods.style_dna doesn't exist, we need to create a mock module
            import sys
            from unittest.mock import MagicMock
            
            # Create a mock module for methods.style_dna
            mock_style_dna_module = MagicMock()
            mock_style_dna_class = MagicMock()
            mock_style_instance = Mock()
            mock_style_instance.get_style_dna.return_value = {"style": "casual"}
            mock_style_dna_class.return_value = mock_style_instance
            mock_style_dna_module.StyleDNAModel = mock_style_dna_class
            
            # Add it to sys.modules temporarily
            sys.modules['methods.style_dna'] = mock_style_dna_module
            
            try:
                # Also mock UserModel to avoid DB connection issues
                with patch('api.routes.closet.UserModel') as MockUserModel:
                    mock_user_instance = Mock()
                    mock_user_instance.get_user_by_id.return_value = {
                        'user_id': 'test-user',
                        'preferences': {}
                    }
                    MockUserModel.return_value = mock_user_instance
                    
                    with patch('methods.closet_analysis.ClosetGapAnalyzer') as MockAnalyzer:
                        mock_instance = Mock()
                        mock_instance.analyze_closet_gaps = Mock(return_value=mock_gap_report)
                        MockAnalyzer.return_value = mock_instance
                        
                        response = client.get("/closet/gaps/enriched")
            finally:
                # Clean up
                if 'methods.style_dna' in sys.modules:
                    del sys.modules['methods.style_dna']
        
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        
        # Check gap enrichment fields added
        if len(data["data"]["gaps"]) > 0:
            gap = data["data"]["gaps"][0]
            assert "outfitUnlockCount" in gap
            assert "integrationScore" in gap
            assert "previewOutfits" in gap
    
    def test_enriched_gaps_feature_disabled(self, client):
        """Test gaps endpoint returns 404 when feature disabled."""
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'false'}):
            response = client.get("/closet/gaps/enriched")
        
        assert response.status_code == 404


class TestAuthenticationRequired:
    """Test that all endpoints require authentication."""
    
    def test_integration_score_no_auth(self):
        """Test integration score endpoint rejects unauthenticated requests."""
        # Create client without auth override
        from api.main import app
        # Ensure no dependency overrides are active
        app.dependency_overrides.clear()
        client = TestClient(app)
        
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.post(
                "/closet/integration-score",
                json={"itemId": "item-1"}
            )
        
        # Should return 401 or 403
        assert response.status_code in [401, 403]
        data = response.json()
        assert data.get("success") is False
    
    def test_orphans_no_auth(self):
        """Test orphans endpoint rejects unauthenticated requests."""
        from api.main import app
        app.dependency_overrides.clear()
        client = TestClient(app)
        
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.get("/closet/orphans")
        
        assert response.status_code in [401, 403]
        data = response.json()
        assert data.get("success") is False
    
    def test_enriched_gaps_no_auth(self):
        """Test enriched gaps endpoint rejects unauthenticated requests."""
        from api.main import app
        app.dependency_overrides.clear()
        client = TestClient(app)
        
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.get("/closet/gaps/enriched")
        
        assert response.status_code in [401, 403]
        data = response.json()
        assert data.get("success") is False


class TestErrorHandling:
    """Test error handling and edge cases."""
    
    def test_empty_closet_integration_score(self, client, mock_db):
        """Test integration scoring with empty closet."""
        mock_db.get_items_by_category = Mock(return_value=[])
        mock_db.get_user_items = Mock(return_value=[])
        
        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.post(
                "/closet/integration-score",
                json={
                    "hypotheticalItem": {
                        "category": "top",
                        "color": "navy",
                        "formality": 5
                    }
                }
            )
        
        assert response.status_code == 200
        data = response.json()
        
        # Empty closet should return low scores
        assert data["data"]["integrationScore"] == 0.0
        assert data["data"]["viableOutfitCount"] == 0
    
    def test_database_error_handling(self, client, mock_db):
        """Test graceful handling of database errors."""
        mock_db.get_items_by_category = Mock(side_effect=Exception("DB connection failed"))

        # Clear integration cache so we don't get a cached result from a prior test
        from utils.cache import integration_cache
        integration_cache.delete_prefix("integration:")

        with patch.dict('os.environ', {'USE_WARDROBE_INTEGRATION': 'true'}):
            response = client.post(
                "/closet/integration-score",
                json={
                    "hypotheticalItem": {
                        "category": "top",
                        "color": "navy",
                        "formality": 5
                    }
                }
            )
        
        # Should return 500 error
        assert response.status_code == 500
        data = response.json()
        assert data.get("success") is False
