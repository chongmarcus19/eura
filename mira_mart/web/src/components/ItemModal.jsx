/**
 * ItemModal Component
 * 
 * Expanded view showing item details and closet compatibility
 */

import React from 'react';
import './ItemModal.css';

const ItemModal = ({ item, isOpen, onClose }) => {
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
            
            {/* Closet Compatibility */}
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
