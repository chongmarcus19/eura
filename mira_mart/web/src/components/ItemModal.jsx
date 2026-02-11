/**
 * ItemModal Component
 * 
 * Expanded view showing item details and closet compatibility
 */

import React, { useEffect, useState } from 'react';
import ApiService from '../services/api';
import './ItemModal.css';

const ItemModal = ({ item: initialItem, isOpen, onClose }) => {
  const [item, setItem] = useState(initialItem);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (initialItem?.mode === 'gap' && !initialItem.best_pairings?.length) {
      loadFullDetail();
    }
  }, [initialItem]);

  const loadFullDetail = async () => {
    try {
      setLoading(true);
      const response = await ApiService.getItem(initialItem.product_id);
      if (response.success && response.data) {
        setItem(response.data);
      }
    } catch (error) {
      console.error('Error loading item detail:', error);
    } finally {
      setLoading(false);
    }
  };

  if (!isOpen || !item) return null;
  
  const handleBackdropClick = (e) => {
    if (e.target === e.currentTarget) {
      onClose();
    }
  };
  
  const handleBuy = () => {
    window.open(item.product_url, '_blank');
  };
  
  return (
    <div className="modal-backdrop" onClick={handleBackdropClick}>
      <div className="modal-content">
        <button className="modal-close" onClick={onClose}>×</button>
        
        <div className="modal-body">
          {/* Left: Image */}
          <div className="modal-image-section">
            <img 
              src={item.image_url || 'https://via.placeholder.com/400x600/CCCCCC/666666?text=No+Image'} 
              alt={item.title}
              onError={(e) => e.target.src = 'https://via.placeholder.com/400x600/CCCCCC/666666?text=No+Image'}
            />
          </div>
          
          {/* Right: Details */}
          <div className="modal-details-section">
            <div className="modal-header">
              <div className="modal-brand">{item.brand}</div>
              <h2 className="modal-title">{item.title}</h2>
              <div className="modal-price">{item.price}</div>
            </div>
            
            <div className="modal-gap">
              <span className="gap-icon">🎯</span>
              <span>Fills your <strong>{item.gap_title}</strong> gap</span>
            </div>
            
            {/* Integration Score & Pairings (Gap Mode) */}
            {item.mode === 'gap' && item.integration_score !== null && (
              <div className="modal-integration">
                <h3 className="integration-title">Closet Integration</h3>
                
                <div className="integration-score-bar">
                  <div className="score-label">
                    <span>Integration Score</span>
                    <span className="score-value">{Math.round(item.integration_score * 100)}%</span>
                  </div>
                  <div className="score-bar">
                    <div 
                      className={`score-fill ${
                        item.integration_score >= 0.7 ? 'score-good' : 
                        item.integration_score >= 0.5 ? 'score-decent' : 'score-poor'
                      }`}
                      style={{ width: `${item.integration_score * 100}%` }}
                    />
                  </div>
                </div>

                {item.verdict && (
                  <p className="integration-verdict">{item.verdict}</p>
                )}

                {item.viable_outfits > 0 && (
                  <p className="integration-info">
                    Works with {item.viable_outfits} items in your closet
                  </p>
                )}

                {loading && (
                  <p className="integration-loading">Loading outfit pairings...</p>
                )}

                {!loading && item.best_pairings && item.best_pairings.length > 0 && (
                  <div className="pairings-section">
                    <h4 className="pairings-title">Best Outfit Pairings</h4>
                    <div className="pairings-list">
                      {item.best_pairings.slice(0, 3).map((pairing, idx) => (
                        <div key={idx} className="pairing-item">
                          <div className="pairing-header">
                            Outfit {idx + 1} • Score: {Math.round((pairing.score || 0) * 100)}%
                          </div>
                          <div className="pairing-items">
                            {pairing.items?.map(i => i.category || 'item').join(' + ') || 'Loading...'}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Starter Mode */}
            {item.mode === 'starter' && (
              <div className="modal-starter">
                <h3 className="starter-title">Wardrobe Essential</h3>
                <p className="starter-text">
                  This is a foundation piece that goes with everything. Perfect for building a versatile wardrobe.
                </p>
              </div>
            )}
            
            {/* Closet Compatibility - Old version for fallback */}
            {item.closet_matches && item.closet_matches.length > 0 && (
              <div className="modal-compatibility">
                <h3 className="compatibility-title">
                  Pairs with {item.closet_matches.length} items in your closet
                </h3>
                <div className="compatibility-list">
                  {item.closet_matches.map((match, idx) => (
                    <div key={idx} className="compatibility-item">
                      <img 
                        src={match.image_url} 
                        alt={match.description}
                        className="compatibility-image"
                      />
                      <div className="compatibility-info">
                        <div className="compatibility-desc">{match.description}</div>
                        <div className="compatibility-brand">{match.brand}</div>
                        <div className="compatibility-score">
                          {Math.round(match.compatibility_score * 100)}% match
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
            
            {/* Actions */}
            <div className="modal-actions">
              <button className="btn btn-primary btn-large" onClick={handleBuy}>
                Buy from {item.brand}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default ItemModal;
